"""Counts from the journals read, sent as statistics sections of their own: what Frontier's Statistics event does
not hold. They cover only the journals the host has read, so they can fall when old journals go.

  Interdictions     Interdiction (Success) of a ship it was legal to stop, EscapeInterdiction, Interdicted
                    (Submitted). An interdiction followed within ILLEGAL_S by CommitCrime of type interdiction was a
                    crime: it is left out here, and counted as that crime in Crimes_Committed
  Missions_<Loop>   MissionCompleted (and its Reward, Donated), MissionFailed, MissionAbandoned, by the loop the
  Missions          mission's Name belongs to (MISSION_LOOPS); missions of no loop in Missions
  Discoveries       Scan with WasDiscovered false, SAAScanComplete of a body whose Scan had WasMapped false,
                    CodexEntry with IsNewEntry; each body or codex entry once
  Deaths            Died (on foot when the killer is a suit, to a commander when one is named, in combat when any
                    killer is named), Resurrect rebuys
  Crimes_Committed  CommitCrime, by CrimeType
  Kills             Bounty, by target ship type (Ship_<journal symbol>), people on foot apart; FactionKillBond,
                    Thargoids apart
  Social            play with other commanders, as counts only; no name is kept past this process:
                      PvP_Kills, Commanders_Interdicted, Interdicted_By_Commanders   one a commander a UTC day
                      Wing_Minutes, Wing_Sessions, Wingmates   a wing, from WingJoin or WingAdd to WingLeave or the
                        end of the game session, counts when it holds ACTIVE_MIN five-minute spans with something
                        done in them (ACTIVE); turning in missions alone is not
                      Crew_Minutes, Crew_Sessions, Crewmates   multicrew, as captain or crew, the same way
                      Friends_Kept   friends on the list for KEPT_DAYS or more since they were added or first seen

Since login (Since): what happened since the latest LoadGame, by loop, as sections Since_Login_<Loop> with the
LoadGame time in Login_Time. The server counts the same from Frontier's copy of the journal to confirm them.

A host may feed the same event twice (a journal read again); each counts once.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

INTERDICTION_KEYS = ('Interdictions_Succeeded', 'Interdictions_Failed', 'Interdictions_Evaded',
                     'Interdictions_Lost', 'Interdictions_Submitted')
MISSION_KEYS = ('Missions_Completed', 'Missions_Failed', 'Missions_Abandoned', 'Mission_Rewards', 'Donations')
DISCOVERY_KEYS = ('First_Discovered', 'First_Mapped', 'Codex_New_Entries')
DEATH_KEYS = ('Deaths', 'Deaths_On_Foot', 'Deaths_To_Commanders', 'Deaths_In_Combat', 'Rebuys', 'Rebuy_Costs')
SOCIAL_KEYS = ('PvP_Kills', 'Commanders_Interdicted', 'Interdicted_By_Commanders', 'Wing_Minutes', 'Wing_Sessions',
               'Wingmates', 'Crew_Minutes', 'Crew_Sessions', 'Crewmates', 'Friends_Kept')

#: Mission sections by loop, and the stems of a mission's Name that put it there, tried in this order.
MISSION_LOOPS = (
    ('Missions_Crime', ('smuggl', 'heist', 'sabotage', 'theft', 'steal', 'piracy', 'illegal')),
    ('Missions_Combat', ('massacre', 'assassin', 'pirate', 'disable', 'defend', 'kill', 'conflict', 'combat',
                         'skirmish', 'reactivat', 'onslaught')),
    ('Missions_Mining', ('mining',)),
    ('Missions_Exploration', ('exploration', 'expedition', 'longdistance', 'survey')),
    ('Missions_Trade', ('delivery', 'deliver', 'collect', 'courier', 'passenger', 'sightsee', 'salvage', 'rescue',
                        'trade', 'cargo', 'tourist', 'evacuat', 'ferry')),
)
MISSION_SECTIONS = tuple(s for s, _ in MISSION_LOOPS) + ('Missions',)

#: Sections whose every key is sent, zeros included, once any is counted.
FIXED = {'Interdictions': INTERDICTION_KEYS, **{s: MISSION_KEYS for s in MISSION_SECTIONS},
         'Discoveries': DISCOVERY_KEYS, 'Deaths': DEATH_KEYS, 'Social': SOCIAL_KEYS}
#: Sections whose keys are what was seen (crime types, ship types).
OPEN = ('Crimes_Committed', 'Kills')
SECTIONS = (*FIXED, *OPEN)
MAX_OPEN_KEYS = 60

#: Seconds after an interdiction in which CommitCrime of type interdiction makes it a crime.
ILLEGAL_S = 90
#: Social: a group (wing or crew) counts with this many five-minute spans of play; friends kept this long.
SPAN_S = 300
ACTIVE_MIN = 2
KEPT_DAYS = 14

#: Events that show a commander playing, not waiting: a span with one of these in it is active.
ACTIVE = frozenset({
    'FSDJump', 'SupercruiseEntry', 'SupercruiseExit', 'Docked', 'Undocked', 'Bounty', 'FactionKillBond',
    'ShipTargeted', 'MarketSell', 'MarketBuy', 'MiningRefined', 'ProspectedAsteroid', 'Scan', 'SAAScanComplete',
    'FSSDiscoveryScan', 'ScanOrganic', 'Touchdown', 'Liftoff', 'Disembark', 'Embark', 'LaunchSRV', 'DockSRV',
    'UnderAttack', 'HullDamage', 'CollectCargo', 'EjectCargo', 'Interdiction', 'Interdicted', 'EscapeInterdiction',
    'PVPKill', 'CargoDepot', 'LaunchFighter', 'CrewLaunchFighter', 'StartJump', 'DockingRequested',
})
SOCIAL_EVENTS = frozenset({
    'PVPKill', 'WingJoin', 'WingAdd', 'WingLeave', 'JoinACrew', 'QuitACrew', 'EndCrewSession', 'CrewMemberJoins',
    'CrewMemberQuits', 'Friends', 'LoadGame', 'Shutdown',
})

SINCE_EVENTS = frozenset({'SellExplorationData', 'MultiSellExplorationData', 'SellOrganicData'})

EVENTS = frozenset({
    'Interdiction', 'Interdicted', 'EscapeInterdiction', 'MissionCompleted', 'MissionFailed', 'MissionAbandoned',
    'Scan', 'SAAScanComplete', 'CodexEntry', 'Died', 'Resurrect', 'CommitCrime', 'Bounty', 'FactionKillBond',
}) | ACTIVE | SOCIAL_EVENTS | SINCE_EVENTS

_IDENT = re.compile(r'[^A-Za-z0-9_]+')


def ident(s: str) -> str:
    return _IDENT.sub('_', s).strip('_')[:80]


def _on_foot(target: str) -> bool:
    return 'suit' in target.lower()


def _ts(ev: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(ev['timestamp']).replace('Z', '+00:00')).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def _who(name) -> bytes | None:
    """A commander as a key for counting each once; the name itself is not kept."""
    n = str(name or '').strip().lower()
    if n.startswith('cmdr '):
        n = n[5:]
    return hashlib.sha1(n.encode()).digest()[:8] if n else None


def mission_section(name) -> str:
    low = str(name or '').lower()
    for section, stems in MISSION_LOOPS:
        if any(s in low for s in stems):
            return section
    return 'Missions'


def _int(v) -> int:
    return int(v) if isinstance(v, (int, float)) and v > 0 else 0


class _Group:
    """One wing or multicrew session."""

    def __init__(self) -> None:
        self.spans: set[int] = set()
        self.people: set[bytes] = set()

    def counts(self) -> bool:
        return len(self.spans) >= ACTIVE_MIN


class Since:
    """What happened since the latest LoadGame, by loop. Rules: Combat Bounty_Kills (Bounty), Bounty_Rewards
    (TotalReward), Bond_Kills (FactionKillBond), Bond_Rewards (Reward); Crime Crimes (CommitCrime), Fine_Value
    (Fine), Bounty_Value (Bounty); Exploration Jumps (FSDJump), Distance_Jumped (JumpDist, rounded), Bodies_Mapped
    (SAAScanComplete), Data_Value (TotalEarnings of SellExplorationData and MultiSellExplorationData); Exobiology
    Samples_Analysed (ScanOrganic Analyse), Data_Value (Value and Bonus of SellOrganicData BioData); Mining Refined
    (MiningRefined), Prospected (ProspectedAsteroid); Trade Tons_Sold and Tons_Bought (Count of MarketSell and
    MarketBuy), Profit ((SellPrice - AvgPricePaid) x Count of MarketSell)."""

    KEYS = {
        'Since_Login_Combat': ('Bounty_Kills', 'Bounty_Rewards', 'Bond_Kills', 'Bond_Rewards'),
        'Since_Login_Crime': ('Crimes', 'Fine_Value', 'Bounty_Value'),
        'Since_Login_Exploration': ('Jumps', 'Distance_Jumped', 'Bodies_Mapped', 'Data_Value'),
        'Since_Login_Exobiology': ('Samples_Analysed', 'Data_Value'),
        'Since_Login_Mining': ('Refined', 'Prospected'),
        'Since_Login_Trade': ('Tons_Sold', 'Tons_Bought', 'Profit'),
    }

    def __init__(self) -> None:
        self.login: int | None = None
        self.c: dict[str, dict[str, float]] = {}

    def reset(self, ts: float | None) -> None:
        self.login = int(ts) if ts else None
        self.c = {s: {k: 0 for k in keys} for s, keys in self.KEYS.items()}

    def _add(self, s: str, k: str, n: float = 1) -> None:
        self.c[s][k] += n

    def note(self, ev: dict) -> None:
        if self.login is None:
            return
        name = ev.get('event')
        if name == 'Bounty':
            self._add('Since_Login_Combat', 'Bounty_Kills')
            self._add('Since_Login_Combat', 'Bounty_Rewards', _int(ev.get('TotalReward')))
        elif name == 'FactionKillBond':
            self._add('Since_Login_Combat', 'Bond_Kills')
            self._add('Since_Login_Combat', 'Bond_Rewards', _int(ev.get('Reward')))
        elif name == 'CommitCrime':
            self._add('Since_Login_Crime', 'Crimes')
            self._add('Since_Login_Crime', 'Fine_Value', _int(ev.get('Fine')))
            self._add('Since_Login_Crime', 'Bounty_Value', _int(ev.get('Bounty')))
        elif name == 'FSDJump':
            self._add('Since_Login_Exploration', 'Jumps')
            d = ev.get('JumpDist')
            self._add('Since_Login_Exploration', 'Distance_Jumped', float(d) if isinstance(d, (int, float)) and d > 0 else 0)
        elif name == 'SAAScanComplete':
            self._add('Since_Login_Exploration', 'Bodies_Mapped')
        elif name in ('SellExplorationData', 'MultiSellExplorationData'):
            self._add('Since_Login_Exploration', 'Data_Value', _int(ev.get('TotalEarnings')))
        elif name == 'ScanOrganic' and ev.get('ScanType') == 'Analyse':
            self._add('Since_Login_Exobiology', 'Samples_Analysed')
        elif name == 'SellOrganicData':
            for b in ev.get('BioData') or []:
                if isinstance(b, dict):
                    self._add('Since_Login_Exobiology', 'Data_Value', _int(b.get('Value')) + _int(b.get('Bonus')))
        elif name == 'MiningRefined':
            self._add('Since_Login_Mining', 'Refined')
        elif name == 'ProspectedAsteroid':
            self._add('Since_Login_Mining', 'Prospected')
        elif name == 'MarketSell':
            n = _int(ev.get('Count'))
            self._add('Since_Login_Trade', 'Tons_Sold', n)
            sp, pp = ev.get('SellPrice'), ev.get('AvgPricePaid')
            if isinstance(sp, (int, float)) and isinstance(pp, (int, float)):
                self._add('Since_Login_Trade', 'Profit', int((sp - pp) * n))
        elif name == 'MarketBuy':
            self._add('Since_Login_Trade', 'Tons_Bought', _int(ev.get('Count')))

    def stats(self) -> dict:
        if self.login is None:
            return {}
        out = {}
        for s, keys in self.c.items():
            if any(keys.values()):
                vals = {k: (round(v) if k == 'Distance_Jumped' else int(v)) for k, v in keys.items()}
                vals['Login_Time'] = self.login
                out[s] = {k: max(0, v) for k, v in vals.items()}
        return out


class Tally:
    def __init__(self) -> None:
        self.counts: dict[str, dict[str, int]] = {s: {} for s in SECTIONS}
        self._seen: set[bytes] = set()
        self._bodies: dict[tuple, bool] = {}       # (system, body) -> WasMapped
        self._discovered: set[tuple] = set()
        self._mapped: set[tuple] = set()
        self._map_pending: set[tuple] = set()
        self._codex: set[tuple] = set()
        self._interdictions: list[tuple[float, str]] = []
        self._daily: set[tuple] = set()
        self._wing: _Group | None = None
        self._crew: _Group | None = None
        self._crew_people: set[bytes] = set()
        self._wingmates: set[bytes] = set()
        self._crewmates: set[bytes] = set()
        self._friends: dict[bytes, list] = {}      # who -> [first seen, last seen, lost]
        self.since = Since()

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
        ts = _ts(ev)
        self._settle(ts)
        if name in ACTIVE and ts is not None:
            span = int(ts // SPAN_S)
            for g in (self._wing, self._crew):
                if g is not None:
                    g.spans.add(span)
        self.since.note(ev)
        h = getattr(self, '_e_' + name, None)
        if h:
            h(ev, ts)

    def _settle(self, ts: float | None) -> None:
        """Interdictions with no crime after them within ILLEGAL_S were legal."""
        if ts is None:
            return
        while self._interdictions and ts - self._interdictions[0][0] > ILLEGAL_S:
            self._add('Interdictions', self._interdictions.pop(0)[1])

    def _daily_once(self, kind: str, who, ts) -> bool:
        w = _who(who)
        if w is None or ts is None:
            return False
        key = (kind, w, int(ts // 86400))
        if key in self._daily:
            return False
        self._daily.add(key)
        return True

    # ── interdictions ──
    def _e_Interdiction(self, ev, ts):
        key = 'Interdictions_Succeeded' if ev.get('Success') else 'Interdictions_Failed'
        if ts is None:
            self._add('Interdictions', key)
        else:
            self._interdictions.append((ts, key))
        if ev.get('IsPlayer') and self._daily_once('interdicted', ev.get('Interdicted'), ts):
            self._add('Social', 'Commanders_Interdicted')

    def _e_Interdicted(self, ev, ts):
        self._add('Interdictions', 'Interdictions_Submitted' if ev.get('Submitted') else 'Interdictions_Lost')
        if ev.get('IsPlayer') and self._daily_once('interdictor', ev.get('Interdictor'), ts):
            self._add('Social', 'Interdicted_By_Commanders')

    def _e_EscapeInterdiction(self, ev, ts):
        self._add('Interdictions', 'Interdictions_Evaded')
        if ev.get('IsPlayer') and self._daily_once('interdictor', ev.get('Interdictor'), ts):
            self._add('Social', 'Interdicted_By_Commanders')

    # ── missions ──
    def _e_MissionCompleted(self, ev, ts=None):
        sec = mission_section(ev.get('Name'))
        self._add(sec, 'Missions_Completed')
        for field, key in (('Reward', 'Mission_Rewards'), ('Donated', 'Donations')):
            v = ev.get(field)
            if isinstance(v, (int, float)) and v > 0:
                self._add(sec, key, int(v))

    def _e_MissionFailed(self, ev, ts=None):
        self._add(mission_section(ev.get('Name')), 'Missions_Failed')

    def _e_MissionAbandoned(self, ev, ts=None):
        self._add(mission_section(ev.get('Name')), 'Missions_Abandoned')

    # ── discoveries ──
    def _e_Scan(self, ev, ts=None):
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

    def _e_SAAScanComplete(self, ev, ts=None):
        body = (ev.get('SystemAddress'), ev.get('BodyID'))
        if None in body:
            return
        if body in self._bodies:
            self._map(body)
        else:
            self._map_pending.add(body)

    def _e_CodexEntry(self, ev, ts=None):
        key = (ev.get('EntryID'), ev.get('Region'))
        if ev.get('IsNewEntry') and key not in self._codex:
            self._codex.add(key)
            self._add('Discoveries', 'Codex_New_Entries')

    # ── deaths ──
    def _e_Died(self, ev, ts=None):
        self._add('Deaths', 'Deaths')
        killers = ev.get('Killers') if isinstance(ev.get('Killers'), list) else [
            {'Name': ev.get('KillerName'), 'Ship': ev.get('KillerShip')}]
        names = [str(k.get('Name') or '') for k in killers if isinstance(k, dict)]
        ships = [str(k.get('Ship') or '') for k in killers if isinstance(k, dict)]
        if any(_on_foot(s) for s in ships):
            self._add('Deaths', 'Deaths_On_Foot')
        if any(n.lower().startswith('cmdr ') for n in names):
            self._add('Deaths', 'Deaths_To_Commanders')
        if any(n.strip() for n in names):
            self._add('Deaths', 'Deaths_In_Combat')

    def _e_Resurrect(self, ev, ts=None):
        if ev.get('Option') == 'rebuy':
            self._add('Deaths', 'Rebuys')
            cost = ev.get('Cost')
            if isinstance(cost, (int, float)) and cost > 0:
                self._add('Deaths', 'Rebuy_Costs', int(cost))

    # ── crimes and kills ──
    def _e_CommitCrime(self, ev, ts):
        t = ident(str(ev.get('CrimeType') or ''))
        if t:
            self._add('Crimes_Committed', t)
        if t.lower() == 'interdiction' and self._interdictions and ts is not None \
                and ts - self._interdictions[-1][0] <= ILLEGAL_S:
            self._interdictions.pop()

    def _e_Bounty(self, ev, ts=None):
        target = str(ev.get('Target') or '').lower()
        if not target:
            return
        if _on_foot(target):
            self._add('Kills', 'People_Killed')
            return
        self._add('Kills', 'Ships_Destroyed')
        self._add('Kills', 'Ship_' + ident(target))

    def _e_FactionKillBond(self, ev, ts=None):
        victim = str(ev.get('VictimFaction') or '')
        self._add('Kills', 'Thargoids_Destroyed' if 'thargoid' in victim.lower() else 'Bond_Kills')

    # ── social ──
    def _e_PVPKill(self, ev, ts):
        if self._daily_once('victim', ev.get('Victim'), ts):
            self._add('Social', 'PvP_Kills')

    def _join(self, attr: str, ev, names) -> None:
        g = getattr(self, attr)
        if g is None:
            g = _Group()
            setattr(self, attr, g)
        for n in names:
            w = _who(n)
            if w is not None:
                g.people.add(w)

    def _close(self, attr: str) -> None:
        g = getattr(self, attr)
        setattr(self, attr, None)
        if g is None or not g.counts():
            return
        kind = 'Wing' if attr == '_wing' else 'Crew'
        self._add('Social', f'{kind}_Minutes', len(g.spans) * SPAN_S // 60)
        self._add('Social', f'{kind}_Sessions')
        (self._wingmates if kind == 'Wing' else self._crewmates).update(g.people)

    def _e_WingJoin(self, ev, ts=None):
        self._join('_wing', ev, ev.get('Others') or [])

    def _e_WingAdd(self, ev, ts=None):
        self._join('_wing', ev, [ev.get('Name')])

    def _e_WingLeave(self, ev, ts=None):
        self._close('_wing')

    def _e_JoinACrew(self, ev, ts=None):
        self._join('_crew', ev, [ev.get('Captain')])

    def _e_CrewMemberJoins(self, ev, ts=None):
        self._join('_crew', ev, [ev.get('Crew')])

    def _e_QuitACrew(self, ev, ts=None):
        self._close('_crew')

    _e_EndCrewSession = _e_QuitACrew

    def _e_CrewMemberQuits(self, ev, ts=None):
        pass

    def _e_LoadGame(self, ev, ts):
        self._close('_wing')
        self._close('_crew')
        self.since.reset(ts)

    def _e_Shutdown(self, ev, ts=None):
        self._close('_wing')
        self._close('_crew')

    def _e_Friends(self, ev, ts):
        w, status = _who(ev.get('Name')), ev.get('Status')
        if w is None or ts is None:
            return
        f = self._friends.get(w)
        if status == 'Lost':
            if f is not None:
                f[2] = True
            return
        if status not in ('Added', 'Online', 'Offline'):
            return
        if f is None or f[2]:
            self._friends[w] = [ts, ts, False]
        else:
            f[1] = max(f[1], ts)

    def _social_extra(self) -> dict[str, int]:
        """Open groups that already count, wingmates and crewmates, and friends kept."""
        out = {}
        for attr, kind, people in (('_wing', 'Wing', self._wingmates), ('_crew', 'Crew', self._crewmates)):
            g = getattr(self, attr)
            mates = set(people)
            if g is not None and g.counts():
                out[f'{kind}_Minutes'] = len(g.spans) * SPAN_S // 60
                out[f'{kind}_Sessions'] = 1
                mates |= g.people
            out[f'{kind}mates'] = len(mates)
        out['Friends_Kept'] = sum(1 for first, last, lost in self._friends.values()
                                  if not lost and last - first >= KEPT_DAYS * 86400)
        return out

    def stats(self, sections) -> dict:
        """The sections with anything counted, of those the protocol takes; since-login sections after them."""
        counts = {s: dict(v) for s, v in self.counts.items()}
        social = counts['Social']
        for k, v in self._social_extra().items():
            if k.endswith('mates') or k == 'Friends_Kept':
                if v:
                    social[k] = v
            elif v:
                social[k] = social.get(k, 0) + v
        out = {}
        for s in SECTIONS:
            got = counts[s]
            if not any(got.values()) or s not in sections:
                continue
            out[s] = {k: got.get(k, 0) for k in FIXED[s]} if s in FIXED else dict(got)
        for s, v in self.since.stats().items():
            if s in sections:
                out[s] = v
        return out
