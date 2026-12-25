"""Furthest from and closest to Sol, from where the commander has been.

Between systems the distance is the arrival star's StarPos from Sol's, in light
years. Inside Sol it is the commander's distance from the Sun itself, from the
DistFromStarLS of Location, Docked, SupercruiseExit and ApproachSettlement;
arriving in Sol says nothing until one of those does.

    Reach()                 .note(ev) for each journal event, in order
      .furthest / .closest  light years, or None before the first fix
    fmt_near(ly)            the smallest unit that reads well: ly, ls, km or m
"""
from __future__ import annotations

import math

#: Light seconds in a light year (Julian year).
LS_PER_LY = 31_557_600.0
KM_PER_LS = 299_792.458
SOL = 'sol'

_POS_EVENTS = frozenset({'Location', 'FSDJump', 'CarrierJump'})
_LS_EVENTS = frozenset({'Location', 'Docked', 'SupercruiseExit', 'ApproachSettlement'})
EVENTS = _POS_EVENTS | _LS_EVENTS


class Reach:
    def __init__(self):
        self.furthest: float | None = None
        self.closest: float | None = None
        self._in_sol = False

    def _take(self, ly: float) -> None:
        if not math.isfinite(ly) or ly < 0:
            return
        self.furthest = ly if self.furthest is None else max(self.furthest, ly)
        self.closest = ly if self.closest is None else min(self.closest, ly)

    def note(self, ev: dict) -> None:
        name = ev.get('event')
        if name in _POS_EVENTS:
            pos = ev.get('StarPos')
            if isinstance(pos, (list, tuple)) and len(pos) == 3:
                try:
                    x, y, z = (float(v) for v in pos)
                except (TypeError, ValueError):
                    return
                ly = math.sqrt(x * x + y * y + z * z)
                self._in_sol = str(ev.get('StarSystem') or '').strip().lower() == SOL or ly == 0
                # Sol's own StarPos is the Sun: inside Sol only the distance
                # from it counts.
                if not self._in_sol:
                    self._take(ly)
        if name in _LS_EVENTS:
            system = ev.get('StarSystem')
            in_sol = (str(system).strip().lower() == SOL) if system else self._in_sol
            ls = ev.get('DistFromStarLS')
            if in_sol and isinstance(ls, (int, float)) and ls >= 0:
                self._take(float(ls) / LS_PER_LY)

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
