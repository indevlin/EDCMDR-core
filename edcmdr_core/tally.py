"""Counts from the journals read, sent as statistics sections of their own: what Frontier's Statistics event does
not hold. They cover only the journals the host has read, so they can fall when old journals go.

  Interdictions     Interdiction (Success), EscapeInterdiction, Interdicted (Submitted)
  Missions          MissionCompleted (and its Reward, Donated), MissionFailed, MissionAbandoned
  Discoveries       Scan with WasDiscovered false, SAAScanComplete of a body whose Scan had WasMapped false,
                    CodexEntry with IsNewEntry; each body or codex entry once
  Deaths            Died (on foot when the killer is a suit, to a commander when one is named), Resurrect rebuys
  Crimes_Committed  CommitCrime, by CrimeType
  Kills             Bounty, by target ship type (Ship_<journal symbol>), people on foot apart; FactionKillBond,
                    Thargoids apart

A host may feed the same event twice (a journal read again); each counts once.
"""
from __future__ import annotations

import hashlib
import json
import re

INTERDICTION_KEYS = ('Interdictions_Succeeded', 'Interdictions_Failed', 'Interdictions_Evaded',
                     'Interdictions_Lost', 'Interdictions_Submitted')
MISSION_KEYS = ('Missions_Completed', 'Missions_Failed', 'Missions_Abandoned', 'Mission_Rewards', 'Donations')
DISCOVERY_KEYS = ('First_Discovered', 'First_Mapped', 'Codex_New_Entries')
DEATH_KEYS = ('Deaths', 'Deaths_On_Foot', 'Deaths_To_Commanders', 'Rebuys', 'Rebuy_Costs')
#: Sections whose every key is sent, zeros included, once any is counted.
FIXED = {'Interdictions': INTERDICTION_KEYS, 'Missions': MISSION_KEYS, 'Discoveries': DISCOVERY_KEYS,
         'Deaths': DEATH_KEYS}
#: Sections whose keys are what was seen (crime types, ship types).
OPEN = ('Crimes_Committed', 'Kills')
SECTIONS = (*FIXED, *OPEN)
MAX_OPEN_KEYS = 60

EVENTS = frozenset({
    'Interdiction', 'Interdicted', 'EscapeInterdiction', 'MissionCompleted', 'MissionFailed', 'MissionAbandoned',
    'Scan', 'SAAScanComplete', 'CodexEntry', 'Died', 'Resurrect', 'CommitCrime', 'Bounty', 'FactionKillBond',
})

_IDENT = re.compile(r'[^A-Za-z0-9_]+')


def ident(s: str) -> str:
    return _IDENT.sub('_', s).strip('_')[:80]


def _on_foot(target: str) -> bool:
    return 'suit' in target.lower()


class Tally:
    def __init__(self) -> None:
        self.counts: dict[str, dict[str, int]] = {s: {} for s in SECTIONS}
        self._seen: set[bytes] = set()
        self._bodies: dict[tuple, bool] = {}       # (system, body) -> WasMapped
        self._discovered: set[tuple] = set()
        self._mapped: set[tuple] = set()
        self._map_pending: set[tuple] = set()
        self._codex: set[tuple] = set()

    def _add(self, section: str, key: str, n: int = 1) -> None:
        sec = self.counts[section]
        if section in OPEN and key not in sec and len(sec) >= MAX_OPEN_KEYS:
            return
        sec[key] = sec.get(key, 0) + n

    def note(self, ev: dict) -> None:
        name = ev.get('event')
        if name not in EVENTS:
            return
        mark = hashlib.sha1(json.dumps(ev, sort_keys=True, default=str).encode()).digest()
        if mark in self._seen:
            return
        self._seen.add(mark)
        getattr(self, '_e_' + name)(ev)

    # ── interdictions ──
    def _e_Interdiction(self, ev):
        self._add('Interdictions', 'Interdictions_Succeeded' if ev.get('Success') else 'Interdictions_Failed')

    def _e_Interdicted(self, ev):
        self._add('Interdictions', 'Interdictions_Submitted' if ev.get('Submitted') else 'Interdictions_Lost')

    def _e_EscapeInterdiction(self, ev):
        self._add('Interdictions', 'Interdictions_Evaded')

    # ── missions ──
    def _e_MissionCompleted(self, ev):
        self._add('Missions', 'Missions_Completed')
        for field, key in (('Reward', 'Mission_Rewards'), ('Donated', 'Donations')):
            v = ev.get(field)
            if isinstance(v, (int, float)) and v > 0:
                self._add('Missions', key, int(v))

    def _e_MissionFailed(self, ev):
        self._add('Missions', 'Missions_Failed')

    def _e_MissionAbandoned(self, ev):
        self._add('Missions', 'Missions_Abandoned')

    # ── discoveries ──
    def _e_Scan(self, ev):
        if ev.get('ScanType') == 'NavBeaconDetail':
            return
        body = (ev.get('SystemAddress'), ev.get('BodyID'))
        if None in body:
            return
        mapped = ev.get('WasMapped')
        if isinstance(mapped, bool):
            self._bodies.setdefault(body, mapped)
            if body in self._map_pending:
                self._map_pending.discard(body)
                self._map(body)
        if ev.get('WasDiscovered') is False and body not in self._discovered:
            self._discovered.add(body)
            self._add('Discoveries', 'First_Discovered')

    def _map(self, body: tuple) -> None:
        if self._bodies.get(body) is False and body not in self._mapped:
            self._mapped.add(body)
            self._add('Discoveries', 'First_Mapped')

    def _e_SAAScanComplete(self, ev):
        body = (ev.get('SystemAddress'), ev.get('BodyID'))
        if None in body:
            return
        if body in self._bodies:
            self._map(body)
        else:
            self._map_pending.add(body)

    def _e_CodexEntry(self, ev):
        key = (ev.get('EntryID'), ev.get('Region'))
        if ev.get('IsNewEntry') and key not in self._codex:
            self._codex.add(key)
            self._add('Discoveries', 'Codex_New_Entries')

    # ── deaths ──
    def _e_Died(self, ev):
        self._add('Deaths', 'Deaths')
        killers = ev.get('Killers') if isinstance(ev.get('Killers'), list) else [
            {'Name': ev.get('KillerName'), 'Ship': ev.get('KillerShip')}]
        names = [str(k.get('Name') or '') for k in killers if isinstance(k, dict)]
        ships = [str(k.get('Ship') or '') for k in killers if isinstance(k, dict)]
        if any(_on_foot(s) for s in ships):
            self._add('Deaths', 'Deaths_On_Foot')
        if any(n.lower().startswith('cmdr ') for n in names):
            self._add('Deaths', 'Deaths_To_Commanders')

    def _e_Resurrect(self, ev):
        if ev.get('Option') == 'rebuy':
            self._add('Deaths', 'Rebuys')
            cost = ev.get('Cost')
            if isinstance(cost, (int, float)) and cost > 0:
                self._add('Deaths', 'Rebuy_Costs', int(cost))

    # ── crimes and kills ──
    def _e_CommitCrime(self, ev):
        t = ident(str(ev.get('CrimeType') or ''))
        if t:
            self._add('Crimes_Committed', t)

    def _e_Bounty(self, ev):
        target = str(ev.get('Target') or '').lower()
        if not target:
            return
        if _on_foot(target):
            self._add('Kills', 'People_Killed')
            return
        self._add('Kills', 'Ships_Destroyed')
        self._add('Kills', 'Ship_' + ident(target))

    def _e_FactionKillBond(self, ev):
        victim = str(ev.get('VictimFaction') or '')
        self._add('Kills', 'Thargoids_Destroyed' if 'thargoid' in victim.lower() else 'Bond_Kills')

    def stats(self, sections) -> dict:
        """The sections with anything counted, of those the protocol takes."""
        out = {}
        for s in SECTIONS:
            got = self.counts[s]
            if not got or s not in sections:
                continue
            out[s] = {k: got.get(k, 0) for k in FIXED[s]} if s in FIXED else dict(got)
        return out
