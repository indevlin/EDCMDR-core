"""config_dir()/settings.json: per-commander sharing and records, shared by every host.

Keys a host adds (journal_dirs, integrations, start_paused…) are kept as they are; only the host that owns them reads them.
Another host may write the file while this one runs: reads pick up its changes (by modification time).
"""
import json
import os
import threading
import time
from pathlib import Path

from . import paths, sharing
from .spec import DELAYS, SHAREABLE, SPEC

FLAGS = ('presence', 'financial', 'name_history')
RECHECK = 1.0
#: Switches with no delay: those covering only undelayed categories.
UNDELAYED = frozenset(f for f, cats in SPEC['share_categories'].items() if set(cats) <= set(SPEC['undelayed']))

#: What each switch is called, for any host's settings; SHAREABLE is in alphabetical order of these.
LABELS = {
    'armory': 'Armory', 'cmdr': 'CMDR PII', 'portrait': 'Codex portrait', 'combat': 'Combat', 'crime': 'Crime',
    'engineering': 'Engineering', 'exobiology': 'Exobiology', 'exploration': 'Exploration', 'fleet': 'Fleet',
    'fleet_carrier': 'Fleet carrier', 'mining': 'Mining', 'social': 'Social', 'squadron': 'Squadron',
    'squadron_carrier': 'Squadron carrier', 'statistics': 'Statistics', 'trade': 'Trade',
    'presence': 'Show when I am in game',
    'financial': 'Financial', 'events': 'EDCMDR Competition',
}

#: What each switch shares, for a host's tooltips.
HELP = {
    'armory': 'Suits, weapons and loadouts, how many you own and bought upgraded, and what you spent on them.',
    'cmdr': 'Location and where ships are kept, Powerplay, ranks and reputation, and deaths.',
    'portrait': 'Your codex portrait.',
    'combat': 'Bounties and bonds, Thargoids, CQC, kills by ship type, interdictions and combat missions.',
    'crime': 'Fines and bounties, crimes by kind, smuggling and crime missions.',
    'engineering': 'Engineers unlocked and their ranks, crafting and material trading.',
    'exobiology': 'Species analysed, first logged and organic data sold.',
    'exploration': 'Systems visited, distance travelled, discoveries and exploration missions.',
    'fleet': 'Ships and their fittings, and what they cost you: ships owned, insurance claims and spending on them.',
    'fleet_carrier': 'Your fleet carrier, its bank included, and its statistics.',
    'mining': 'Mining figures and mining missions.',
    'social': 'Play with other commanders, as counts only: time in wings and multicrew, friends kept, and PvP.',
    'squadron': 'Your squadron, your rank in it, and your squadron statistics.',
    'squadron_carrier': 'The squadron carrier you manage, its bank included.',
    'statistics': 'Wealth, MercCoins, crew, multicrew, other missions, and the rest of your statistics.',
    'trade': 'Trading, passengers, search and rescue, and trade missions.',
    'presence': 'Whether you are in game now.',
}

#: The financial switch, as hosts say it.
FINANCIAL_HELP = ('Also publish credit amounts and values (profits, earnings, spending, balances, net worth, and ship '
                  'and module values) for every section you have chosen to share. Off, those sections show counts '
                  'only. Carriers are shared whole, with or without this.')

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
    """Prefs as flat keys for a host's own config: Share_<switch>, Delay_<switch>, Financial, NameHistory,
    SquadEvents."""
    out = {}
    for c in SHAREABLE:
        out[f'Share_{c}'] = bool(prefs['presence'] if c == 'presence' else prefs['share'].get(c, False))
        out[f'Delay_{c}'] = 0 if c in UNDELAYED else int(prefs['delay'].get(c, 0))
    out['Financial'] = bool(prefs.get('financial'))
    out['NameHistory'] = bool(prefs.get('name_history'))
    out['SquadEvents'] = bool(prefs.get('events', True))
    return out


def from_flat(flat: dict) -> dict:
    """Prefs from to_flat()'s keys, with the rules every host applies: presence is a switch and a flag,
    undelayed switches have no delay, unknown delays become none. Keys from before the switches (Share_<category>,
    Wealth, no Financial) are read through sharing.upgrade(); a loop split out of statistics (shares_v2) with no
    key of its own follows Share_statistics."""
    if 'Financial' not in flat and any(k.startswith('Share_') for k in flat):
        old = {'share': {}, 'delay': {}, 'name_history': bool(flat.get('NameHistory', False)),
               'events': bool(flat.get('SquadEvents', True))}
        for k, v in flat.items():
            if k.startswith('Share_'):
                old['share'][k[6:]] = bool(v)
            elif k.startswith('Delay_'):
                try:
                    old['delay'][k[6:]] = int(v) if int(v) in DELAYS else 0
                except (TypeError, ValueError):
                    pass
        old['presence'] = old['share'].get('presence', False)
        return sharing.upgrade(old)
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
    p['financial'] = bool(flat.get('Financial', False))
    p['name_history'] = bool(flat.get('NameHistory', False))
    p['events'] = bool(flat.get('SquadEvents', True))
    for c in SPEC['shares_v2']:
        if f'Share_{c}' not in flat:
            p['share'][c], p['delay'][c] = p['share']['statistics'], p['delay']['statistics']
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
            if stored and sharing.legacy(stored):
                stored = sharing.upgrade(stored)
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
