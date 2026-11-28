"""config_dir()/settings.json: per-commander sharing and records, shared by every host.

Keys a host adds (journal_dirs, integrations, start_paused…) are kept as they are; only the host that owns them reads them.
"""
import json
import os
import threading
from pathlib import Path

from . import paths
from .spec import DELAYS, SHAREABLE

FLAGS = ('presence', 'wealth', 'name_history')


def default_prefs() -> dict:
    return {'share': {c: False for c in SHAREABLE}, 'delay': {c: 0 for c in SHAREABLE},
            **{k: False for k in FLAGS}}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or paths.config_dir() / 'settings.json'
        self.lock = threading.RLock()
        self.data: dict = {'commanders': {}}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text()))
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        with self.lock:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data, indent=2))
            if os.name != 'nt':
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)

    def prefs(self, fid: str) -> dict:
        with self.lock:
            stored = self.data['commanders'].setdefault(fid, {}).get('prefs') or {}
            p = default_prefs()
            p['share'].update({k: bool(v) for k, v in stored.get('share', {}).items() if k in p['share']})
            p['delay'].update({k: int(v) for k, v in stored.get('delay', {}).items()
                               if k in p['delay'] and int(v) in DELAYS})
            for k in FLAGS:
                p[k] = bool(stored.get(k, False))
            return p

    def set_prefs(self, fid: str, prefs: dict) -> None:
        with self.lock:
            self.data['commanders'].setdefault(fid, {})['prefs'] = prefs
            self.save()

    def commander(self, fid: str) -> dict:
        with self.lock:
            return dict(self.data['commanders'].get(fid, {}))

    def set_commander(self, fid: str, **kw) -> None:
        with self.lock:
            self.data['commanders'].setdefault(fid, {}).update(kw)
            self.save()

    def forget_commander(self, fid: str) -> None:
        with self.lock:
            self.data['commanders'].pop(fid, None)
            self.save()
