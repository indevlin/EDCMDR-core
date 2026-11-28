"""The EDCMDR config directory, shared by every host on this computer: keys, settings, publisher lock."""
import os
import sys
from pathlib import Path


def config_dir() -> Path:
    env = os.environ.get('EDCMDR_HOME')
    if env:
        p = Path(env)
    elif sys.platform == 'win32':
        p = Path(os.environ.get('APPDATA', Path.home() / 'AppData' / 'Roaming')) / 'EDCMDR'
    elif sys.platform == 'darwin':
        p = Path.home() / 'Library' / 'Application Support' / 'EDCMDR'
    else:
        p = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'edcmdr'
    p.mkdir(parents=True, exist_ok=True)
    if sys.platform != 'win32':
        os.chmod(p, 0o700)
    return p
