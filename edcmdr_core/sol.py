"""Furthest from and closest to Sol, from where the commander has been.

Between systems the distance is the arrival star's StarPos from Sol's, in light
years. Inside Sol it is the commander's distance from the Sun itself, from the
DistFromStarLS of SupercruiseExit, ApproachSettlement and Docked; arriving in
Sol says nothing until one of those does.

Closest is a distance the commander lived through. A close point counts only
once they dock or touch down afterwards, in the same system and the same
session (no new journal, LoadGame or Shutdown before; a journal's continuation
file is the same session), and no ship of theirs is lost within five minutes of
it: dying on foot or in an SRV loses no ship. Location gives no close point: it follows a
restart or a respawn.

    Reach()                 .note(ev) for each journal event, in order
      .furthest / .closest  light years, or None before the first fix
    fmt_near(ly)            the smallest unit that reads well: ly, ls, km or m
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

#: Light seconds in a light year (Julian year).
LS_PER_LY = 31_557_600.0
KM_PER_LS = 299_792.458
SOL = 'sol'
#: A ship lost this long after a close point voids it.
SURVIVE = timedelta(minutes=5)

_POS_EVENTS = frozenset({'Location', 'FSDJump', 'CarrierJump'})
_LS_EVENTS = frozenset({'Docked', 'SupercruiseExit', 'ApproachSettlement'})
_LANDED = frozenset({'Docked', 'Touchdown'})
_BREAKS = frozenset({'Fileheader', 'LoadGame', 'Shutdown'})
_MODE = frozenset({'Died', 'Disembark', 'Embark', 'LaunchSRV', 'LaunchVessel', 'DockSRV', 'DockVessel'})
EVENTS = _POS_EVENTS | _LS_EVENTS | _LANDED | _BREAKS | _MODE


def _when(ev: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(ev['timestamp']).replace('Z', '+00:00'))
    except (KeyError, ValueError):
        return None


class Reach:
    def __init__(self):
        self.furthest: float | None = None
        self.closest: float | None = None
        self._in_sol = False
        self._system = ''
        self._mode = 'ship'
        self._pending: list[tuple[float, datetime]] = []   # not yet docked or landed
        self._landed: list[tuple[float, datetime]] = []    # docked or landed, not yet five minutes

    def _far(self, ly: float) -> None:
        if math.isfinite(ly) and ly >= 0:
            self.furthest = ly if self.furthest is None else max(self.furthest, ly)

    def _near(self, ly: float, when: datetime | None) -> None:
        if when is not None and math.isfinite(ly) and ly >= 0:
            self._pending.append((ly, when))

    def _settle(self, now: datetime | None) -> None:
        if now is None:
            return
        keep = []
        for ly, at in self._landed:
            if now - at >= SURVIVE:
                self.closest = ly if self.closest is None else min(self.closest, ly)
            else:
                keep.append((ly, at))
        self._landed = keep

    def note(self, ev: dict) -> None:
        name = ev.get('event')
        when = _when(ev)
        self._settle(when)
        if name in _BREAKS:
            # A continuation file (part 2 and up) carries on the same session.
            if not (name == 'Fileheader' and isinstance(ev.get('part'), int) and ev['part'] >= 2):
                self._pending = []
            return
        if name == 'Died':
            if self._mode == 'ship':
                self._pending = []
                if when is not None:
                    self._landed = [(ly, at) for ly, at in self._landed if when - at > SURVIVE]
            self._mode = 'ship'
            return
        if name in _MODE:
            self._mode = {'Disembark': 'foot', 'LaunchSRV': 'srv', 'LaunchVessel': 'srv'}.get(
                name, 'srv' if name == 'Embark' and ev.get('SRV') else 'ship')
            return
        if name in _POS_EVENTS:
            pos = ev.get('StarPos')
            system = str(ev.get('StarSystem') or '').strip().lower()
            if system != self._system:
                self._pending = []          # left before docking or landing
            self._system = system
            if isinstance(pos, (list, tuple)) and len(pos) == 3:
                try:
                    x, y, z = (float(v) for v in pos)
                except (TypeError, ValueError):
                    return
                ly = math.sqrt(x * x + y * y + z * z)
                self._in_sol = system == SOL or ly == 0
                # Sol's own StarPos is the Sun: inside Sol only the distance
                # from it counts.
                if not self._in_sol:
                    self._far(ly)
                    if name != 'Location':
                        self._near(ly, when)
            if name == 'CarrierJump' and ev.get('Docked'):
                self._land()
            return
        if name in _LS_EVENTS:
            system = ev.get('StarSystem')
            in_sol = (str(system).strip().lower() == SOL) if system else self._in_sol
            ls = ev.get('DistFromStarLS')
            if in_sol and isinstance(ls, (int, float)) and ls >= 0:
                self._far(float(ls) / LS_PER_LY)
                self._near(float(ls) / LS_PER_LY, when)
        if name in _LANDED and (name != 'Touchdown' or ev.get('PlayerControlled', True)):
            self._land()

    def _land(self) -> None:
        self._landed += self._pending
        self._pending = []

    def settle(self, now: datetime | None = None) -> None:
        """Count landed close points five minutes old by ``now`` (the clock by
        default): the journal may say nothing more after a landing."""
        from datetime import timezone
        self._settle(now or datetime.now(timezone.utc))

    def stats(self) -> dict:
        """The statistics section: {"Furthest_From_Sol", "Closest_To_Sol"} in ly."""
        out = {}
        if self.furthest is not None:
            out['Furthest_From_Sol'] = round(self.furthest, 2)
        if self.closest is not None:
            out['Closest_To_Sol'] = float(f'{self.closest:.6g}')
        return out


def fmt_near(ly: float | None) -> str:
    """"4.38 ly", "0.02 ly", "493.2 ls", "1,234,567 km", "820 m"."""
    if ly is None:
        return '—'
    ly = float(ly)
    if ly >= 0.01:
        return f'{ly:,.2f} ly'
    ls = ly * LS_PER_LY
    if ls >= 1:
        return f'{ls:,.1f} ls'
    km = ls * KM_PER_LS
    if km >= 1:
        return f'{km:,.0f} km'
    return f'{km * 1000:,.0f} m'
