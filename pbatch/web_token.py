"""Owned private credentials for the local, read-only Web entry point."""
from __future__ import annotations

import os
from pathlib import Path
import secrets

from .hub_oauth_config import private_bytes
from .hub_user_credential_files import _open_directory
from .user_dirs import pbatch_config_home

MAX_BYTES = 4096
ERROR = "Web access token must be a private owned regular file containing one bounded token"


def checked_token(value: str) -> str:
    token = value.strip()
    if (not token or len(token.encode('utf-8')) > MAX_BYTES or not token.isascii()
            or any(ord(char) < 33 or ord(char) > 126 for char in token)):
        raise ValueError(ERROR)
    return token


def read_credential(path: Path) -> str:
    try:
        return checked_token(private_bytes(path, MAX_BYTES).decode('utf-8'))
    except (OSError, ValueError, UnicodeError):
        raise ValueError(ERROR) from None


def _publish(directory: int) -> None:
    name = '.access-token-' + secrets.token_hex(16)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(name, flags, 0o600, dir_fd=directory)
    try:
        raw = memoryview((secrets.token_urlsafe(32) + '\n').encode('ascii'))
        while raw:
            written = os.write(descriptor, raw)
            if written <= 0:
                raise ValueError(ERROR)
            raw = raw[written:]
        os.fsync(descriptor)
        try:
            os.link(name, 'access-token', src_dir_fd=directory,
                    dst_dir_fd=directory, follow_symlinks=False)
            os.fsync(directory)
        except FileExistsError:
            pass
    finally:
        os.close(descriptor)
        os.unlink(name, dir_fd=directory)


def default_credential() -> tuple[str, Path]:
    path = Path(os.path.abspath(pbatch_config_home() / 'web/access-token'))
    directory = None
    try:
        directory = _open_directory(str(path.parent), create=True)
        if not path.exists():
            _publish(directory)
        return read_credential(path), path
    except Exception:
        raise ValueError(ERROR) from None
    finally:
        if directory is not None:
            os.close(directory)
