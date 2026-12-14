"""Exact declarations and pinned metadata; displayed paths never authorize reads."""
import hashlib
import json
import os
from pathlib import Path
import stat
import unicodedata

from .hub_file_snapshot_models import validate_snapshot_paths
from .task_center_io import checked_path, display
from .task_output_protocol import MAX_FILE_BYTES, OutputError
from .workspace_bundle import validate_outputs
from .workspace_files import _file_fingerprint as signature, _open_root, _open_relative_parent


class _Unavailable(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def digest(value):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode('ascii')).hexdigest()


def label(value):
    text = display(value, 2048) if isinstance(value, str) else '无效的产物路径声明'
    text = ''.join(char for char in text if unicodedata.category(char) not in {'Cc', 'Cf'})
    return text.encode('utf-8', errors='backslashreplace')[:2048].decode('utf-8', errors='ignore')


def _relative(value, source):
    if (not isinstance(value, str) or not value or len(value.encode('utf-8')) > 2048
            or '\\' in value or any(unicodedata.category(c) in {'Cc', 'Cf'} for c in value)):
        raise _Unavailable('invalid_declaration')
    candidate = Path(value)
    if '//' in value or any(part in {'.', '..'} for part in value.split('/')):
        raise _Unavailable('unsafe_path')
    if not candidate.is_absolute():
        if not source['workspace']:
            raise _Unavailable('unresolved')
        return source['workspace'], value
    roots = [source['data_dir'], *([source['workspace']] if source['workspace'] else [])]
    for root in sorted(roots, key=len, reverse=True):
        try:
            return root, candidate.relative_to(root).as_posix()
        except ValueError:
            continue
    raise _Unavailable('outside_registered_roots')


def metadata(root, relative):
    root = checked_path(root)
    descriptor = _open_root(root)
    parent = None
    try:
        identity = signature(os.fstat(descriptor))[:2]
        parent, name = _open_relative_parent(descriptor, relative)
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise _Unavailable('not_regular_file')
        if signature(os.stat(checked_path(root), follow_symlinks=False))[:2] != identity:
            raise OutputError('output_changed')
        return {'root': str(root), 'relative': relative, 'identity': identity,
                'stat': signature(info)}
    finally:
        if parent is not None:
            os.close(parent)
        os.close(descriptor)


def _location(value, source):
    root, relative = _relative(value, source)
    try:
        validate_outputs([relative])
    except ValueError:
        raise _Unavailable('unsafe_path') from None
    try:
        validate_snapshot_paths([relative])
    except ValueError:
        raise _Unavailable('private_path') from None
    checked_path(Path(root) / relative)
    return metadata(root, relative)


def entry(value, source, task_id):
    ref = 'out-' + digest([source['source_id'], task_id, value])[:32]
    public = {'ref': ref, 'path': label(value), 'availability': 'unavailable',
              'bytes': None, 'previewable': False, 'validation': 'not_reverified'}
    private = {'declaration': digest(value)}
    try:
        private.update(_location(value, source))
        size = private['stat'][2]
        public.update(bytes=size if size <= 2 ** 53 - 1 else None,
                      availability='too_large' if size > MAX_FILE_BYTES else 'available',
                      previewable=size <= MAX_FILE_BYTES)
    except FileNotFoundError:
        public['availability'] = 'missing'
    except _Unavailable as exc:
        public['availability'] = exc.code
    except OutputError:
        raise
    except PermissionError:
        public['availability'] = 'unavailable'
    except (OSError, ValueError, UnicodeError, RuntimeError):
        public['availability'] = 'unsafe_path'
    return public, private
