"""Locate only owned capture entrypoints in source, wheel or frozen installs."""
from pathlib import Path

from .launcher import bundle_root, is_frozen


def capture_script(name='capture-web-files.py'):
    if name not in {'capture-web-files.py', 'preview-task-outputs.py'}:
        raise ValueError('unknown capture script')
    if is_frozen():
        return bundle_root() / 'scripts' / name
    source = Path(__file__).resolve().parent.parent / 'scripts' / name
    if source.is_file():
        return source
    from .assets import _distribution_asset_root
    root = _distribution_asset_root()
    if root is None:
        raise ValueError('owned capture script unavailable')
    return root / 'scripts' / name
