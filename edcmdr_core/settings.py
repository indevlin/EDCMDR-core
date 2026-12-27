"""config_dir()/settings.json: per-commander sharing and records, shared by every host.

Keys a host adds (journal_dirs, integrations, start_paused…) are kept as they are; only the host that owns them reads them.
Another host may write the file while this one runs: reads pick up its changes (by modification time).
"""
import json
import os
import threading
import time
from pathlib import Path

from . import paths
from .spec import DELAYS, SHAREABLE, SPEC

FLAGS = ('presence', 'wealth', 'name_history')
RECHECK = 1.0
UNDELAYED = frozenset(SPEC['undelayed'])

#: What each shareable section is called, for any host's settings.
LABELS = {
    'location': 'Location and where ships are kept', 'ranks': 'Ranks and reputation',
    'statistics': 'Lifetime statistics (leaderboards)', 'fleet': 'Fleet and fittings',
    'armory': 'Suits, weapons and loadouts',
    'carriers': 'Fleet carrier and squadron carrier',
    'engineering': 'Engineers', 'powerplay': 'Powerplay', 'squadron': 'Squadron and rank',
    'portrait': 'Codex portrait', 'presence': 'Show when I am in game',
    'events': 'EDCMDR Competition',
}

#: What the events switch means, for a host's Sharing page.
EVENTS_HELP = ("Required for EDCMDR Contests and Squad Goals. Contests are run by edcmdr.com, with rewards, for a "
               "leaderboard record or for the most of something within set times; every verified commander with "
               "this on is entered. Squad Goals are your squadron leader's events, shown only to your squadron "
               "and invited commanders. For either, ED Commanders reads your journal from Frontier for the days "
               "they cover, using your Frontier sign-in, and counts only what Frontier confirms. Off, you count in "
               "no contest or event.")


def default_prefs() -> dict:
    return {'share': {c: False for c in SHAREABLE}, 'delay': {c: 0 for c in SHAREABLE},
            **{k: False for k in FLAGS}, 'events': True}


def to_flat(prefs: dict) -> dict:
    """Prefs as flat keys for a host's own config: Share_<section>, Delay_<section>, Wealth, NameHistory,
    SquadEvents."""
    out = {}
    for c in SHAREABLE:
        out[f'Share_{c}'] = bool(prefs['presence'] if c == 'presence' else prefs['share'].get(c, False))
        out[f'Delay_{c}'] = 0 if c in UNDELAYED else int(prefs['delay'].get(c, 0))
    out['Wealth'] = bool(prefs.get('wealth'))
    out['NameHistory'] = bool(prefs.get('name_history'))
    out['SquadEvents'] = bool(prefs.get('events', True))
    return out


def from_flat(flat: dict) -> dict:
    """Prefs from to_flat()'s keys, with the rules every host applies: presence is a section and a flag,
    net worth needs statistics, undelayed sections have no delay, unknown delays become none."""
    p = default_prefs()
    for c in SHAREABLE:
        on = bool(flat.get(f'Share_{c}', False))
        p['share'][c] = on
        if c == 'presence':
            p['presence'] = on
        try:
            d = int(flat.get(f'Delay_{c}', 0))
        except (TypeError, ValueError):
            d = 0
        p['delay'][c] = 0 if c in UNDELAYED or d not in DELAYS else d
    p['wealth'] = bool(flat.get('Wealth', False)) and p['share'].get('statistics', False)
    p['name_history'] = bool(flat.get('NameHistory', False))
    p['events'] = bool(flat.get('SquadEvents', True))
    return p


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or paths.config_dir() / 'settings.json'
        self.lock = threading.RLock()
        self.data: dict = {'commanders': {}}
        self._mtime: tuple | None = None
        self._checked = 0.0
        self._load()

    def _stamp(self) -> tuple | None:
        """Which version of the file is on disk. Every save replaces the file, so its identity changes even when
        two saves fall in one tick of the clock (about 15 ms on Windows, where the time alone would match)."""
        try:
            st = self.path.stat()
            return st.st_ino, st.st_size, st.st_mtime_ns
        except OSError:
            return None

    def _load(self) -> None:
        stamp = self._stamp()
        if stamp is None:
            return
        try:
            got = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if isinstance(got, dict):
            self.data.update(got)
            self.data.setdefault('commanders', {})
        self._mtime = stamp

    def refresh(self, force: bool = False) -> bool:
        """Re-read the file if another host changed it; reads look at most every RECHECK seconds, writes always
        (force) so they merge before saving. True when it re-read."""
        with self.lock:
            now = time.monotonic()
            if not force and now - self._checked < RECHECK:
                return False
            self._checked = now
            stamp = self._stamp()
            if stamp is None or stamp == self._mtime:
                return False
            self._load()
            return True

    def save(self) -> None:
        with self.lock:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data, indent=2), encoding='utf-8')
            if os.name != 'nt':
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self._mtime = self._stamp()

    def prefs(self, fid: str) -> dict:
        with self.lock:
            self.refresh()
            stored = self.data['commanders'].setdefault(fid, {}).get('prefs') or {}
            p = default_prefs()
            p['share'].update({k: bool(v) for k, v in stored.get('share', {}).items() if k in p['share']})
            p['delay'].update({k: int(v) for k, v in stored.get('delay', {}).items()
                               if k in p['delay'] and int(v) in DELAYS})
            for k in FLAGS:
                p[k] = bool(stored.get(k, False))
            p['events'] = bool(stored.get('events', True))
            return p

    def set_prefs(self, fid: str, prefs: dict) -> None:
        with self.lock:
            self.refresh(force=True)
            self.data['commanders'].setdefault(fid, {})['prefs'] = prefs
            self.save()

    def commander(self, fid: str) -> dict:
        with self.lock:
            self.refresh()
            return dict(self.data['commanders'].get(fid, {}))

    def set_commander(self, fid: str, **kw) -> None:
        with self.lock:
            self.refresh(force=True)
            self.data['commanders'].setdefault(fid, {}).update(kw)
            self.save()

    def forget_commander(self, fid: str) -> None:
        with self.lock:
            self.refresh(force=True)
            self.data['commanders'].pop(fid, None)
            self.save()
