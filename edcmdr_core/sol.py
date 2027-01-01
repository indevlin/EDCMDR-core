"""Furthest from Sol, from where the commander has been.

Between systems the distance is the arrival star's StarPos from Sol's, in light
years. Inside Sol it is the commander's distance from the Sun itself, from the
DistFromStarLS of SupercruiseExit, ApproachSettlement and Docked.

Closest to Sol is not kept: Frontier does not record how close a commander gets
to the star itself (a drop at the star carries no distance).

    Reach()                 .note(ev) for each journal event, in order
      .furthest             light years, or None before the first fix
    fmt_near(ly)            the smallest unit that reads well: ly, ls, km or m
"""
from __future__ import annotations

import math

#: Light seconds in a light year (Julian year).
LS_PER_LY = 31_557_600.0
KM_PER_LS = 299_792.458
SOL = 'sol'

_POS_EVENTS = frozenset({'Location', 'FSDJump', 'CarrierJump'})
_LS_EVENTS = frozenset({'Docked', 'SupercruiseExit', 'ApproachSettlement'})
EVENTS = _POS_EVENTS | _LS_EVENTS


class Reach:
    def __init__(self):
        self.furthest: float | None = None
        self._in_sol = False

    def _far(self, ly: float) -> None:
        if math.isfinite(ly) and ly >= 0:
            self.furthest = ly if self.furthest is None else max(self.furthest, ly)

    def note(self, ev: dict) -> None:
        name = ev.get('event')
        if name in _POS_EVENTS:
            pos = ev.get('StarPos')
            system = str(ev.get('StarSystem') or '').strip().lower()
            if isinstance(pos, (list, tuple)) and len(pos) == 3:
                try:
                    x, y, z = (float(v) for v in pos)
                except (TypeError, ValueError):
                    return
                ly = math.sqrt(x * x + y * y + z * z)
                self._in_sol = system == SOL or ly == 0
                # Sol's own StarPos is the Sun: inside Sol only the distance from it counts.
                if not self._in_sol:
                    self._far(ly)
            return
        if name in _LS_EVENTS:
            system = ev.get('StarSystem')
            in_sol = (str(system).strip().lower() == SOL) if system else self._in_sol
            ls = ev.get('DistFromStarLS')
            if in_sol and isinstance(ls, (int, float)) and ls >= 0:
                self._far(float(ls) / LS_PER_LY)

    def settle(self, now=None) -> None:
        """Nothing waits to be counted; kept for callers from when close points did."""
        return None

    def stats(self) -> dict:
        """The statistics section: {"Furthest_From_Sol"} in ly."""
        return {} if self.furthest is None else {'Furthest_From_Sol': round(self.furthest, 2)}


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
