"""Local Web credentials are bounded, private and atomically created without overwrite."""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture
def directory(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('PBATCH_HOME', raising=False)
    return tmp_path / 'config/pbatch/web'


def test_default_credential_creation_is_private_stable_and_concurrent(directory):
    from pbatch.web_token import default_credential
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(lambda _: default_credential(), range(4)))
    assert len({token for token, _ in values}) == 1
    token, path = values[0]
    assert path == directory / 'access-token'
    assert len(token) >= 32 and path.read_text().strip() == token
    assert directory.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    assert sorted(item.name for item in directory.iterdir()) == ['access-token']


@pytest.mark.parametrize('kind', ['symlink', 'fifo', 'public', 'empty', 'oversized', 'bad_utf8', 'multiline'])
def test_existing_invalid_credential_is_rejected_without_repair(directory, tmp_path, kind):
    from pbatch.web_token import read_credential
    path = tmp_path / 'token'
    if kind == 'symlink':
        target = tmp_path / 'secret'; target.write_text('secret'); target.chmod(0o600); path.symlink_to(target)
    elif kind == 'fifo': os.mkfifo(path)
    else:
        raw = {'public': b'private', 'empty': b'', 'oversized': b'x' * 4097,
               'bad_utf8': b'\xff', 'multiline': b'first\nsecond'}[kind]
        path.write_bytes(raw); path.chmod(0o644 if kind == 'public' else 0o600)
    before = path.lstat()
    raw_before = path.read_bytes() if kind not in {'symlink', 'fifo'} else None
    with pytest.raises(ValueError): read_credential(path)
    after = path.lstat()
    fields = ('st_dev', 'st_ino', 'st_uid', 'st_gid', 'st_mode', 'st_size', 'st_mtime_ns')
    assert tuple(getattr(after, field) for field in fields) == tuple(getattr(before, field) for field in fields)
    if raw_before is not None:
        assert path.read_bytes() == raw_before


def test_default_directory_symlink_is_rejected(directory, tmp_path):
    from pbatch.web_token import default_credential
    target = tmp_path / 'target'; target.mkdir(mode=0o700)
    directory.parent.mkdir(parents=True); directory.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError): default_credential()
    assert list(target.iterdir()) == []
