"""edcmdr_core: spec, envelope vectors, signed replies, settings and the publisher, against a fake server."""
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socketserver
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix='edcmdr-core-test-'))
os.environ['EDCMDR_HOME'] = str(TMP / 'home')
os.environ.pop('EDCMDR_BUILD_KEY', None)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from edcmdr_core import keys, proto, spec  # noqa: E402
from edcmdr_core.proto import Client, ProtoError  # noqa: E402
from edcmdr_core.publisher import Publisher, digest, journal_line  # noqa: E402
from edcmdr_core.settings import Settings  # noqa: E402
from edcmdr_core.single import PublisherLock  # noqa: E402
from edcmdr_core.state import EVENTS, Commander  # noqa: E402

SERVER = Ed25519PrivateKey.generate()
BUILD = Ed25519PrivateKey.generate()
VECTORS = json.loads((ROOT / 'tests' / 'vectors.json').read_text(encoding='utf-8'))


class TestSpec(unittest.TestCase):
    def test_matches_lock(self):
        lock = json.loads((ROOT / 'protocol.lock').read_text(encoding='utf-8'))
        self.assertEqual(spec.SHA256, lock['sha256'])

    def test_shareable_leaves_out_always_shared(self):
        self.assertNotIn('identity', spec.SHAREABLE)
        self.assertIn('fleet', spec.SHAREABLE)


class TestShipNames(unittest.TestCase):
    def test_copperhead(self):
        from edcmdr_core.state import ship_name
        self.assertEqual(ship_name('MediumSmuggler01'), 'Copperhead')


class TestVectors(unittest.TestCase):
    def test_envelope_bytes_and_signatures(self):
        k = Ed25519PrivateKey.from_private_bytes(keys.unb64u(VECTORS['seed']))
        b = keys.from_secret(VECTORS['build_seed'])
        self.assertEqual(keys.b64u(keys.raw_pub(k)), VECTORS['key'])
        self.assertEqual(keys.key_id(keys.raw_pub(b)), VECTORS['build_id'])
        for c in VECTORS['cases']:
            raw = proto.envelope(k, c['fid'], c['kind'], c['body'], c['ts'], c['seq'],
                                 'EDCMDR-vectors', '20261127', 'linux')
            self.assertEqual(raw.decode(), c['raw'], c['kind'])
            self.assertEqual(keys.b64u(k.sign(raw)), c['sig'], c['kind'])
            self.assertEqual(keys.b64u(b.sign(raw)), c['build_sig'], c['kind'])
            self.assertEqual(proto.reply_ref(raw), c['re'], c['kind'])


class TestKeys(unittest.TestCase):
    def test_commander_key_is_stable_and_private(self):
        a = keys.commander_key('F42')
        self.assertEqual(keys.raw_pub(a), keys.raw_pub(keys.commander_key('F42')))
        f = Path(os.environ['EDCMDR_HOME']) / 'keys' / 'F42.key'
        if os.name != 'nt':
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        keys.drop_commander_key('F42')
        self.assertFalse(f.exists())

    def test_build_key_order(self):
        seed = keys.b64u(BUILD.private_bytes_raw())
        os.environ['EDCMDR_BUILD_KEY'] = keys.b64u(Ed25519PrivateKey.generate().private_bytes_raw())
        try:
            got = keys.load_build_key(seed)
            self.assertEqual(keys.raw_pub(got), keys.raw_pub(BUILD), 'the embedded key wins over the environment')
            self.assertNotEqual(keys.raw_pub(keys.load_build_key(None)), keys.raw_pub(BUILD))
        finally:
            del os.environ['EDCMDR_BUILD_KEY']


class TestSettings(unittest.TestCase):
    def test_host_keys_survive(self):
        p = TMP / 'shared.json'
        p.write_text(json.dumps({'journal_dirs': ['/x'], 'start_paused': True,
                                 'commanders': {'F1': {'integrations': {'inara': {'enabled': True}}}}}), encoding='utf-8')
        s = Settings(p)
        prefs = s.prefs('F1')
        prefs['share']['cmdr'] = True
        s.set_prefs('F1', prefs)
        d = json.loads(p.read_text(encoding='utf-8'))
        self.assertEqual(d['journal_dirs'], ['/x'])
        self.assertTrue(d['start_paused'])
        self.assertTrue(d['commanders']['F1']['integrations']['inara']['enabled'])
        self.assertTrue(Settings(p).prefs('F1')['share']['cmdr'])

    def test_flat_round_trip(self):
        from edcmdr_core.settings import from_flat, to_flat
        flat = to_flat(Settings(TMP / 'flat.json').prefs('F1'))
        flat.update(Share_statistics=True, Delay_statistics=86400, Share_presence=True, Financial=True,
                    Delay_portrait=3600, Delay_cmdr=7)
        p = from_flat(flat)
        self.assertTrue(p['presence'] and p['share']['presence'], 'presence is a switch and a flag')
        self.assertTrue(p['financial'])
        self.assertEqual(p['delay']['portrait'], 0, 'portraits are never delayed')
        self.assertEqual(p['delay']['cmdr'], 0, 'unknown delay becomes none')
        self.assertEqual(to_flat(p), to_flat(from_flat(to_flat(p))))
        self.assertEqual(sorted(k for k in to_flat(p) if not k.startswith(('Share_', 'Delay_'))),
                         ['Financial', 'NameHistory', 'SquadEvents'])

    def test_sees_another_hosts_change(self):
        a, b = Settings(TMP / 'two.json'), Settings(TMP / 'two.json')
        a._checked = b._checked = -10.0
        p = a.prefs('F1')
        p['share']['fleet'] = True
        a.set_prefs('F1', p)
        b._checked = -10.0
        self.assertTrue(b.prefs('F1')['share']['fleet'], 'the other instance re-reads a changed file')
        b.set_commander('F1', pub_id='x')
        a._checked = -10.0
        self.assertTrue(a.prefs('F1')['share']['fleet'], 'b merged before writing, so a keeps its change')
        self.assertEqual(a.commander('F1')['pub_id'], 'x')

    def test_two_saves_in_one_clock_tick(self):
        """Windows can stamp two quick saves with the same time; the other instance must still see the second."""
        a, b = Settings(TMP / 'tick.json'), Settings(TMP / 'tick.json')
        b.set_commander('F1', pub_id='one')
        a._checked = -10.0
        self.assertEqual(a.commander('F1')['pub_id'], 'one')
        t = os.stat(TMP / 'tick.json').st_mtime_ns
        b.set_commander('F1', pub_id='two')
        os.utime(TMP / 'tick.json', ns=(t, t))          # the same time as the save before
        a._checked = -10.0
        self.assertEqual(a.commander('F1')['pub_id'], 'two')

    def test_events_switch_defaults_on(self):
        from edcmdr_core.settings import from_flat, to_flat
        s = Settings(TMP / 'events.json')
        self.assertTrue(s.prefs('F1')['events'], 'on unless switched off')
        self.assertTrue(from_flat({})['events'])
        p = s.prefs('F1')
        p['events'] = False
        s.set_prefs('F1', p)
        self.assertFalse(s.prefs('F1')['events'])
        self.assertEqual(to_flat(s.prefs('F1'))['SquadEvents'], False)

    def test_bad_delay_dropped(self):
        s = Settings(TMP / 'delay.json')
        s.set_prefs('F1', {'share': {'cmdr': True}, 'delay': {'cmdr': 7}, 'financial': False})
        self.assertEqual(s.prefs('F1')['delay']['cmdr'], 0)

    def test_prefs_from_before_the_switches(self):
        from edcmdr_core.settings import from_flat
        s = Settings(TMP / 'legacy.json')
        s.set_prefs('F1', {'share': {'statistics': True, 'ranks': True, 'location': True, 'carriers': True},
                           'delay': {'statistics': 3600, 'ranks': 86400}, 'wealth': True, 'presence': False})
        p = s.prefs('F1')
        self.assertEqual(sorted(k for k, v in p['share'].items() if v),
                         ['combat', 'exobiology', 'exploration', 'fleet_carrier', 'mining', 'squadron_carrier',
                          'statistics', 'trade'],
                         'crime starts off; CMDR PII needs location, ranks and powerplay all shared before')
        self.assertFalse(p['financial'])
        self.assertEqual(p['delay']['combat'], 3600)
        f = from_flat({'Share_statistics': True, 'Share_location': True, 'Share_ranks': True, 'Share_powerplay': True,
                       'Delay_ranks': 86400, 'Wealth': True, 'SquadEvents': False})
        self.assertTrue(f['share']['cmdr'] and f['share']['combat'] and not f['share']['crime'])
        self.assertEqual((f['delay']['cmdr'], f['financial'], f['events']), (86400, False, False))
        f = from_flat({'Share_statistics': True, 'Delay_statistics': 3600, 'Financial': True})
        self.assertTrue(f['share']['trade'] and f['share']['exploration'] and not f['share']['social'])
        self.assertEqual(f['delay']['mining'], 3600)


class TestSharing(unittest.TestCase):
    """What is stripped before anything is sent."""

    def prefs(self, *on, financial=False):
        from edcmdr_core.settings import default_prefs
        p = default_prefs()
        for f in on:
            p['share'][f] = True
        p['financial'] = financial
        return p

    def test_statistics_by_group_and_financial(self):
        from edcmdr_core import sharing
        st = {'Combat': {'Bounties_Claimed': 3, 'Bounty_Hunting_Profit': 9}, 'Crime': {'Fines': 1},
              'Crimes_Committed': {'onFoot_murder': 2}, 'Interdictions': {'Interdictions_Evaded': 1},
              'Exploration': {'Systems_Visited': 5, 'Exploration_Profits': 8, 'Future_Profits': 1},
              'Bank_Account': {'Current_Wealth': 100}}
        got = sharing.strip('statistics', st, self.prefs('exploration', 'combat'))
        self.assertEqual(got, {'Combat': {'Bounties_Claimed': 3}, 'Interdictions': {'Interdictions_Evaded': 1},
                               'Exploration': {'Systems_Visited': 5}})
        got = sharing.strip('statistics', st, self.prefs('crime', financial=True))
        self.assertEqual(got, {'Crime': {'Fines': 1}, 'Crimes_Committed': {'onFoot_murder': 2}})
        self.assertEqual(sharing.strip('statistics', st, self.prefs('statistics', financial=True))['Bank_Account'],
                         {'Current_Wealth': 100})
        bank = {'Bank_Account': {'Current_Wealth': 100, 'Owned_Ship_Count': 3, 'Spent_On_Ships': 9, 'Suits_Owned': 2,
                                 'Spent_On_Suits': 5, 'MercCoins_Current': 1, 'Premium_Stock_Bought': 27,
                                 'Spent_On_Premium_Stock': 115750000}}
        self.assertEqual(sharing.strip('statistics', bank, self.prefs('fleet'))['Bank_Account'], {'Owned_Ship_Count': 3})
        self.assertEqual(sharing.strip('statistics', bank, self.prefs('armory', financial=True))['Bank_Account'],
                         {'Suits_Owned': 2, 'Spent_On_Suits': 5, 'Premium_Stock_Bought': 27,
                          'Spent_On_Premium_Stock': 115750000})
        self.assertEqual(sharing.strip('statistics', bank, self.prefs('armory'))['Bank_Account'],
                         {'Suits_Owned': 2, 'Premium_Stock_Bought': 27}, 'upgraded suits and weapons bought')
        self.assertEqual(sharing.group('Bank_Account', 'MercCoins_Current'), 'statistics')
        self.assertEqual(sharing.group('Deaths'), 'cmdr')
        self.assertEqual(sharing.group('Missions_Trade'), 'trade')
        self.assertEqual(sharing.group('Social'), 'social')
        self.assertEqual(sharing.group('Crew'), 'statistics')

    def test_prefs_from_before_the_loops_follow_statistics(self):
        from edcmdr_core import sharing
        old = {'share': {'statistics': True, 'combat': False}, 'delay': {'statistics': 86400}, 'financial': False}
        self.assertTrue(sharing.legacy(old))
        p = sharing.upgrade(old)
        self.assertEqual([p['share'][f] for f in ('exploration', 'exobiology', 'mining', 'trade', 'social')],
                         [True, True, True, True, False])
        self.assertEqual(p['delay']['trade'], 86400)
        self.assertFalse(sharing.legacy(p))

    def test_fleet_carriers_and_categories(self):
        from edcmdr_core import sharing
        fleet = {'current': 1, 'ships': [{'id': 1, 'name': 'A', 'value': 5, 'rebuy': 1, 'modules': [{'item': 'x', 'value': 2}]}]}
        got = sharing.strip('fleet', fleet, self.prefs('fleet'))
        self.assertEqual((got['ships'][0]['value'], got['ships'][0]['rebuy'], got['ships'][0]['modules'][0]['value']),
                         (None, None, None))
        self.assertEqual(fleet['ships'][0]['value'], 5, 'the host\'s own data is not changed')
        carriers = {'carriers': [{'type': 'FleetCarrier', 'balance': 1}, {'type': 'SquadronCarrier', 'balance': 2}]}
        got = sharing.strip('carriers', carriers, self.prefs('squadron_carrier'))
        self.assertEqual(got['carriers'], [{'type': 'SquadronCarrier', 'balance': 2}], 'balance kept without financial')
        p = self.prefs('cmdr')
        self.assertTrue(all(sharing.shared(p, c) for c in ('location', 'ranks', 'powerplay', 'statistics')))
        self.assertTrue(sharing.shared(self.prefs('armory'), 'statistics'), 'suits and weapons owned')
        self.assertFalse(sharing.shared(self.prefs('portrait'), 'statistics'))
        self.assertTrue(sharing.shared(p, 'identity'))


class TestSolReach(unittest.TestCase):
    """Furthest from and closest to Sol, sent as statistics section Travel.
    Closest counts a close point only once the commander docks or lands after
    it in the same system and session, and loses no ship within five minutes."""

    def _c(self, *events):
        c = Commander('F1')
        for minute, ev in events:
            h, m = divmod(minute, 60)
            c.handle(dict(ev, timestamp=f'2026-01-01T{h:02d}:{m:02d}:00Z'))
        return c

    SOL = {'event': 'FSDJump', 'StarSystem': 'Sol', 'StarPos': [0, 0, 0]}
    NEAR = {'event': 'SupercruiseExit', 'StarSystem': 'Sol', 'Body': 'Mercury', 'DistFromStarLS': 193.6}
    DOCK = {'event': 'Docked', 'StarSystem': 'Sol', 'StationName': 'Galileo', 'DistFromStarLS': 503.1}
    LAND = {'event': 'Touchdown', 'PlayerControlled': True, 'StarSystem': 'Sol', 'Body': 'Mercury'}
    TICK = {'event': 'Music', 'MusicTrack': 'Exploration'}

    def _closest(self, *events):
        return self._c(*events).categories().get('statistics', {}).get('Travel', {}).get('Closest_To_Sol')

    def test_furthest_between_systems(self):
        c = self._c((0, {'event': 'FSDJump', 'StarSystem': 'Lave', 'StarPos': [75.75, 48.75, 70.75]}),
                    (1, {'event': 'CarrierJump', 'StarSystem': 'Colonia', 'StarPos': [-9530.5, -910.28125, 19808.125]}))
        self.assertAlmostEqual(c.categories()['statistics']['Travel']['Furthest_From_Sol'], 22000.46, places=1)

    def test_a_close_point_counts_after_a_landing_and_five_minutes(self):
        from edcmdr_core import sol
        self.assertEqual(sol.fmt_near(self._closest((0, self.SOL), (10, self.NEAR), (12, self.LAND),
                                                    (16, self.TICK), (18, self.TICK))), '193.6 ls')
        c = self._c((0, self.SOL), (10, self.NEAR), (12, self.LAND), (14, self.TICK))
        self.assertEqual(c.reach._landed and c.reach.closest, None, 'not yet five minutes by the journal')
        self.assertIsNotNone(c.categories()['statistics']['Travel']['Closest_To_Sol'],
                             'nothing after the landing: five minutes by the clock')
        self.assertEqual(sol.fmt_near(1e-12), '9 km')
        self.assertEqual(sol.fmt_near(4.377), '4.38 ly')

    def test_no_dock_or_landing_no_count(self):
        self.assertIsNone(self._closest((0, self.SOL), (10, self.NEAR), (30, self.TICK)))

    def test_a_ship_lost_within_five_minutes_voids_it(self):
        died = {'event': 'Died'}
        self.assertIsNone(self._closest((0, self.SOL), (10, self.NEAR), (12, self.LAND), (14, died), (30, self.TICK)))
        # the dock after a death counts only its own distance
        self.assertAlmostEqual(
            self._closest((0, self.SOL), (10, self.NEAR), (11, died), (12, self.DOCK), (30, self.TICK)),
            503.1 / 31557600)

    def test_dying_on_foot_loses_no_ship(self):
        self.assertIsNotNone(self._closest(
            (0, self.SOL), (10, self.NEAR), (12, self.LAND),
            (13, {'event': 'Disembark', 'SRV': False, 'Taxi': False, 'OnPlanet': True}),
            (14, {'event': 'Died'}), (30, self.TICK)))

    def test_a_restart_before_landing_voids_it(self):
        for brk in ({'event': 'Shutdown'}, {'event': 'LoadGame', 'Commander': 'X'},
                    {'event': 'Fileheader', 'part': 1}):
            self.assertIsNone(self._closest((0, self.SOL), (10, self.NEAR), (11, brk),
                                            (20, self.LAND), (30, self.TICK)), brk)
        self.assertIsNotNone(self._closest((0, self.SOL), (10, self.NEAR), (11, {'event': 'Fileheader', 'part': 2}),
                                           (20, self.LAND), (30, self.TICK)), 'a continuation file')

    def test_location_after_a_restart_is_no_close_point(self):
        loc = {'event': 'Location', 'StarSystem': 'Sol', 'StarPos': [0, 0, 0], 'Docked': False,
               'DistFromStarLS': 0.5}
        self.assertIsNone(self._closest((0, loc), (1, self.LAND), (30, self.TICK)))

    def test_leaving_the_system_before_landing_voids_it(self):
        c = self._c((0, self.SOL), (10, self.NEAR),
                    (12, {'event': 'FSDJump', 'StarSystem': 'Lave', 'StarPos': [75.75, 48.75, 70.75]}),
                    (20, {'event': 'Docked', 'StarSystem': 'Lave', 'StationName': 'Lave Station'}),
                    (30, self.TICK))
        self.assertAlmostEqual(c.reach.closest, 114.5, places=0, msg='only Lave, where it docked')

    def test_travel_rides_with_frontiers_statistics(self):
        c = self._c((0, {'event': 'Statistics', 'Combat': {'Bounties_Claimed': 3}}),
                    (1, self.SOL), (2, self.DOCK), (9, self.TICK))
        stats = c.categories()['statistics']
        self.assertEqual(stats['Combat'], {'Bounties_Claimed': 3})
        self.assertAlmostEqual(stats['Travel']['Closest_To_Sol'], 503.1 / 31557600)
        self.assertIn('Travel', spec.SPEC['statistics_sections'])
        self.assertIn('Travel.Closest_To_Sol', spec.SPEC['statistics_may_fall'])
        for e in ('SupercruiseExit', 'ApproachSettlement', 'Touchdown', 'Died', 'Embark'):
            self.assertIn(e, EVENTS)


class TestInterdictions(unittest.TestCase):
    """Interdiction counts, sent as statistics section Interdictions: Frontier's statistics have none."""

    def _c(self, *events):
        c = Commander('F1')
        for i, ev in enumerate(events):
            c.handle(dict(ev, timestamp=f'2026-01-01T00:{i:02d}:00Z'))
        return c

    def test_each_outcome_is_counted(self):
        c = self._c({'event': 'Interdiction', 'Success': True, 'Interdicted': 'A', 'IsPlayer': False},
                    {'event': 'Interdiction', 'Success': True, 'Interdicted': 'B', 'IsPlayer': False},
                    {'event': 'Interdiction', 'Success': False, 'Interdicted': 'C', 'IsPlayer': False},
                    {'event': 'EscapeInterdiction', 'Interdictor': 'D', 'IsPlayer': False},
                    {'event': 'Interdicted', 'Submitted': False, 'Interdictor': 'E', 'IsPlayer': False},
                    {'event': 'Interdicted', 'Submitted': True, 'Interdictor': 'F', 'IsPlayer': False},
                    {'event': 'Interdicted', 'Submitted': True, 'Interdictor': 'G', 'IsPlayer': False})
        self.assertEqual(c.categories()['statistics']['Interdictions'],
                         {'Interdictions_Succeeded': 2, 'Interdictions_Failed': 1, 'Interdictions_Evaded': 1,
                          'Interdictions_Lost': 1, 'Interdictions_Submitted': 2})
        self.assertIn('Interdictions', spec.SPEC['statistics_sections'])
        self.assertIn('Interdictions.*', spec.SPEC['statistics_may_fall'], 'journals can be deleted')
        for e in ('Interdiction', 'Interdicted', 'EscapeInterdiction'):
            self.assertIn(e, EVENTS)

    def test_an_event_fed_twice_counts_once_and_none_sends_nothing(self):
        ev = {'event': 'EscapeInterdiction', 'Interdictor': 'D', 'timestamp': '2026-01-01T00:00:00Z'}
        c = Commander('F1')
        c.handle(dict(ev))
        c.handle(dict(ev))
        self.assertEqual(c.categories()['statistics']['Interdictions']['Interdictions_Evaded'], 1)
        c = self._c({'event': 'Statistics', 'Combat': {'Bounties_Claimed': 3}})
        self.assertNotIn('Interdictions', c.categories()['statistics'])


class TestJournalCounts(unittest.TestCase):
    """Missions, Discoveries, Deaths, Crimes_Committed and Kills, counted from the journals read."""

    def _c(self, *events):
        c = Commander('F1')
        for i, ev in enumerate(events):
            c.handle(dict(ev, timestamp=f'2026-01-01T{i // 60:02d}:{i % 60:02d}:00Z'))
        return c.categories()['statistics']

    def test_sections_are_in_the_spec_and_may_fall(self):
        from edcmdr_core import tally
        for s in tally.SECTIONS:
            self.assertIn(s, spec.SPEC['statistics_sections'])
            self.assertIn(s + '.*', spec.SPEC['statistics_may_fall'])
            self.assertNotIn(s, ('Combat', 'Crime', 'Exploration'), 'not a Frontier section')
        self.assertLessEqual(len(spec.SPEC['statistics_sections']), spec.SPEC['limits']['stat_sections'])
        for e in tally.EVENTS:
            self.assertIn(e, EVENTS)

    def test_missions(self):
        s = self._c({'event': 'MissionCompleted', 'MissionID': 1, 'Reward': 1000},
                    {'event': 'MissionCompleted', 'MissionID': 2, 'Donated': 450000},
                    {'event': 'MissionFailed', 'MissionID': 3},
                    {'event': 'MissionAbandoned', 'MissionID': 4})
        self.assertEqual(s['Missions'], {'Missions_Completed': 2, 'Missions_Failed': 1, 'Missions_Abandoned': 1,
                                         'Mission_Rewards': 1000, 'Donations': 450000})

    def test_discoveries_count_each_body_once(self):
        a = {'event': 'Scan', 'ScanType': 'Detailed', 'SystemAddress': 9, 'BodyID': 1, 'WasDiscovered': False, 'WasMapped': False}
        s = self._c(a, dict(a, ScanType='AutoScan'),
                    {'event': 'Scan', 'ScanType': 'Detailed', 'SystemAddress': 9, 'BodyID': 2, 'WasDiscovered': True, 'WasMapped': False},
                    {'event': 'Scan', 'ScanType': 'Detailed', 'SystemAddress': 9, 'BodyID': 3, 'WasDiscovered': True, 'WasMapped': True},
                    {'event': 'SAAScanComplete', 'SystemAddress': 9, 'BodyID': 1},
                    {'event': 'SAAScanComplete', 'SystemAddress': 9, 'BodyID': 2},
                    {'event': 'SAAScanComplete', 'SystemAddress': 9, 'BodyID': 3},
                    {'event': 'SAAScanComplete', 'SystemAddress': 9, 'BodyID': 4},
                    {'event': 'Scan', 'ScanType': 'Detailed', 'SystemAddress': 9, 'BodyID': 4, 'WasDiscovered': True, 'WasMapped': False},
                    {'event': 'CodexEntry', 'EntryID': 7, 'Region': 'R', 'IsNewEntry': True},
                    {'event': 'CodexEntry', 'EntryID': 8, 'Region': 'R'})
        self.assertEqual(s['Discoveries'], {'First_Discovered': 1, 'First_Mapped': 3, 'Codex_New_Entries': 1})

    def test_deaths(self):
        s = self._c({'event': 'Died', 'KillerName': 'Stanton Luna', 'KillerShip': 'rangedsuitai_class1'},
                    {'event': 'Resurrect', 'Option': 'rejoin', 'Cost': 0},
                    {'event': 'Died', 'Killers': [{'Name': 'Cmdr Someone', 'Ship': 'anaconda'}, {'Name': 'X', 'Ship': 'eagle'}]},
                    {'event': 'Resurrect', 'Option': 'rebuy', 'Cost': 2500000})
        self.assertEqual(s['Deaths'], {'Deaths': 2, 'Deaths_On_Foot': 1, 'Deaths_To_Commanders': 1,
                                       'Deaths_In_Combat': 2, 'Rebuys': 1, 'Rebuy_Costs': 2500000})

    def test_crimes_and_kills_by_kind(self):
        s = self._c({'event': 'CommitCrime', 'CrimeType': 'onFoot_murder', 'Faction': 'A'},
                    {'event': 'CommitCrime', 'CrimeType': 'onFoot_murder', 'Faction': 'B'},
                    {'event': 'CommitCrime', 'CrimeType': 'dockingMinorTresspass', 'Faction': 'A'},
                    {'event': 'Bounty', 'Target': 'Eagle', 'TotalReward': 10},
                    {'event': 'Bounty', 'Target': 'eagle', 'TotalReward': 20},
                    {'event': 'Bounty', 'Target': 'assaultsuitai_class2', 'TotalReward': 30},
                    {'event': 'FactionKillBond', 'VictimFaction': 'X', 'Reward': 1},
                    {'event': 'FactionKillBond', 'VictimFaction': '$faction_Thargoid;', 'Reward': 1})
        self.assertEqual(s['Crimes_Committed'], {'onFoot_murder': 2, 'dockingMinorTresspass': 1})
        self.assertEqual(s['Kills'], {'Ships_Destroyed': 2, 'Ship_eagle': 2, 'People_Killed': 1,
                                      'Bond_Kills': 1, 'Thargoids_Destroyed': 1})

    def test_an_event_fed_twice_counts_once(self):
        c = Commander('F1')
        ev = {'event': 'MissionFailed', 'MissionID': 3, 'timestamp': '2026-01-01T00:00:00Z'}
        c.handle(dict(ev))
        c.handle(dict(ev))
        self.assertEqual(c.categories()['statistics']['Missions']['Missions_Failed'], 1)


class TestLoopsSocialSince(unittest.TestCase):
    """Interdictions that were crimes, missions by loop, play with other commanders, and since login."""

    def _c(self, *events):
        c = Commander('F1')
        for t, ev in events:
            c.handle(dict(ev, timestamp=datetime.fromtimestamp(1767225600 + t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')))
        return c.categories().get('statistics', {})

    def test_an_interdiction_followed_by_its_crime_is_not_combat(self):
        s = self._c((0, {'event': 'Interdiction', 'Success': True, 'Interdicted': 'A', 'IsPlayer': False}),
                    (20, {'event': 'CommitCrime', 'CrimeType': 'interdiction', 'Faction': 'X', 'Bounty': 400}),
                    (200, {'event': 'Interdiction', 'Success': True, 'Interdicted': 'B', 'IsPlayer': False}),
                    (400, {'event': 'Bounty', 'Target': 'eagle', 'TotalReward': 10}))
        self.assertEqual(s['Interdictions']['Interdictions_Succeeded'], 1)
        self.assertEqual(s['Crimes_Committed'], {'interdiction': 1})

    def test_missions_by_loop(self):
        s = self._c((0, {'event': 'MissionCompleted', 'Name': 'Mission_Massacre_name', 'Reward': 5}),
                    (1, {'event': 'MissionCompleted', 'Name': 'Mission_Delivery_name', 'Reward': 7}),
                    (2, {'event': 'MissionFailed', 'Name': 'Mission_Smuggle_name'}),
                    (3, {'event': 'MissionAbandoned', 'Name': 'Mission_Mining_name'}),
                    (4, {'event': 'MissionCompleted', 'Name': 'Mission_AltruismCredits_name', 'Donated': 9}))
        self.assertEqual(s['Missions_Combat']['Mission_Rewards'], 5)
        self.assertEqual(s['Missions_Trade']['Missions_Completed'], 1)
        self.assertEqual(s['Missions_Crime']['Missions_Failed'], 1)
        self.assertEqual(s['Missions_Mining']['Missions_Abandoned'], 1)
        self.assertEqual(s['Missions']['Donations'], 9)
        from edcmdr_core import sharing
        for sec in ('Missions_Combat', 'Missions_Trade', 'Missions_Crime', 'Missions_Mining', 'Missions_Exploration'):
            self.assertIn(sec, spec.SPEC['statistics_sections'])
            self.assertNotEqual(sharing.group(sec), 'statistics')

    def test_a_wing_counts_only_with_play_in_it(self):
        join = {'event': 'WingJoin', 'Others': ['Cmdr A', 'B']}
        turn_in = {'event': 'MissionCompleted', 'Name': 'Mission_Delivery_Wing_name', 'Reward': 1}
        s = self._c((0, join), (60, turn_in), (120, {'event': 'WingLeave'}))
        self.assertNotIn('Social', s, 'join, turn in, leave: nothing')
        s = self._c((0, join), (10, {'event': 'FSDJump', 'StarSystem': 'X', 'StarPos': [1, 1, 1], 'JumpDist': 1}),
                    (400, {'event': 'Bounty', 'Target': 'eagle', 'TotalReward': 1}), (700, {'event': 'WingLeave'}))
        self.assertEqual((s['Social']['Wing_Minutes'], s['Social']['Wing_Sessions'], s['Social']['Wingmates']), (10, 1, 2))

    def test_pvp_once_a_day_and_friends_kept(self):
        kill = {'event': 'PVPKill', 'Victim': 'Cmdr Z', 'CombatRank': 3}
        day = 86400
        s = self._c((0, kill), (60, dict(kill, CombatRank=4)), (day + 5, kill),
                    (0, {'event': 'Friends', 'Status': 'Online', 'Name': 'Pal'}),
                    (15 * day, {'event': 'Friends', 'Status': 'Offline', 'Name': 'Pal'}),
                    (1, {'event': 'Friends', 'Status': 'Added', 'Name': 'Brief'}),
                    (16 * day, {'event': 'Friends', 'Status': 'Lost', 'Name': 'Brief'}))
        self.assertEqual(s['Social']['PvP_Kills'], 2)
        self.assertEqual(s['Social']['Friends_Kept'], 1)
        self.assertNotIn('Pal', json.dumps(s))

    def test_since_login(self):
        s = self._c((0, {'event': 'Bounty', 'Target': 'eagle', 'TotalReward': 100}),
                    (10, {'event': 'LoadGame', 'Commander': 'X', 'GameMode': 'Solo'}),
                    (20, {'event': 'Bounty', 'Target': 'eagle', 'TotalReward': 300}),
                    (30, {'event': 'FSDJump', 'StarSystem': 'X', 'StarPos': [1, 1, 1], 'JumpDist': 10.4}),
                    (40, {'event': 'FSDJump', 'StarSystem': 'Y', 'StarPos': [2, 1, 1], 'JumpDist': 10.4}),
                    (50, {'event': 'MarketSell', 'Count': 10, 'SellPrice': 100, 'AvgPricePaid': 60}))
        self.assertEqual(s['Since_Login_Combat'], {'Bounty_Kills': 1, 'Bounty_Rewards': 300, 'Bond_Kills': 0,
                                                   'Bond_Rewards': 0, 'Login_Time': 1767225610})
        self.assertEqual(s['Since_Login_Exploration']['Distance_Jumped'], 21)
        self.assertEqual(s['Since_Login_Trade']['Profit'], 400)
        self.assertNotIn('Since_Login_Crime', s)
        from edcmdr_core import sharing
        self.assertFalse(sharing.financial('Since_Login_Combat', 'Bounty_Kills'))
        self.assertTrue(sharing.financial('Since_Login_Combat', 'Bounty_Rewards'))


class Fake(BaseHTTPRequestHandler):
    mode = 'ok'
    log: list = []
    events: dict = {}
    more: list = []
    sync_fail: dict = {}
    confirm: dict = {}
    confirm_due = False

    def log_message(self, *a):
        pass

    def _reply(self, obj, status=200, sign=True, key=SERVER):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        if sign:
            self.send_header('X-EDCMDR-Server', keys.key_id(keys.raw_pub(key)))
            self.send_header('X-EDCMDR-Reply-Sig', keys.b64u(key.sign(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Fake.agent = self.headers.get('User-Agent', '')
        n = self.path.split('n=')[1]
        self._reply({'ok': True, 'kind': 'hello', 'n': n if Fake.mode != 'nonce' else 'x' * 20, 'protocols': [1],
                     'time': int(time.time()) + 100})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        env = json.loads(raw)
        _, sig = self.headers['X-EDCMDR-Build'].split('.')
        BUILD.public_key().verify(keys.unb64u(sig), raw)
        re_ = keys.b64u(hashlib.sha256(raw).digest())[:22]
        if Fake.mode == 'unsigned':
            return self._reply({'ok': True, 're': re_}, sign=False)
        if Fake.mode == 'wrongkey':
            return self._reply({'ok': True, 're': re_}, key=Ed25519PrivateKey.generate())
        if Fake.mode == 'wrongre':
            return self._reply({'ok': True, 're': 'x' * 22})
        if Fake.mode == 'claimed':
            return self._reply({'ok': False, 're': re_, 'code': 'claimed', 'message': 'held'}, 403)
        Fake.last = env
        Fake.log.append(env)
        if env['kind'] == 'events':
            return self._reply({'ok': True, 're': re_, 'verified': True, **Fake.events})
        if env['kind'] == 'event-sync':
            if Fake.sync_fail:
                return self._reply({'ok': False, 're': re_, **Fake.sync_fail}, Fake.sync_fail.get('status', 400))
            return self._reply({'ok': True, 're': re_, 'synced': True, 'more': Fake.more.pop(0) if Fake.more else False})
        if env['kind'] == 'confirm':
            if 'code' in Fake.confirm:
                return self._reply({'ok': False, 're': re_, **Fake.confirm}, Fake.confirm.get('status', 400))
            Fake.confirm_due = False
            return self._reply({'ok': True, 're': re_, 'verified': True, 'confirm': False, 'checked': True, **Fake.confirm})
        self._reply({'ok': True, 'kind': env['kind'], 're': re_, 'pub_id': 'k7q2m9xd4a', 'confirm': Fake.confirm_due,
                     'accepted': list(env['body'].get('categories', {}))})


class LocalServer(ThreadingHTTPServer):
    """No reverse lookup of 127.0.0.1 on start (HTTPServer.server_bind's getfqdn), which can hang for seconds."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = '127.0.0.1', self.server_address[1]


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = LocalServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        os.environ['EDCMDR_DEV_SERVER_KEY'] = keys.b64u(keys.raw_pub(SERVER))
        cls.base = f'http://127.0.0.1:{cls.httpd.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        Fake.mode = 'ok'
        Fake.log = []
        Fake.events = {}
        Fake.confirm = {}
        Fake.confirm_due = False
        Fake.more = []
        Fake.sync_fail = {}

    def client(self, name='TestHost'):
        return Client(name, '20261127', BUILD, self.base)


class TestProto(Served):
    def setUp(self):
        super().setUp()
        self.c = self.client()
        self.k = Ed25519PrivateKey.generate()

    def test_hello_sets_clock(self):
        self.c.hello()
        self.assertGreaterEqual(self.c.clock_offset, 99)

    def test_host_names_itself(self):
        self.c.hello()
        self.assertEqual(Fake.agent, 'TestHost/20261127')
        self.c.push(self.k, 'F1', 'prefs', {})
        self.assertEqual(Fake.last['client']['name'], 'TestHost')
        self.assertEqual(Fake.last['client']['version'], '20261127')

    def test_unsigned_reply_says_so(self):
        Fake.mode = 'unsigned'
        with self.assertRaises(ProtoError) as e:
            self.c.push(self.k, 'F1', 'prefs', {})
        self.assertIn('unsigned', str(e.exception))

    def test_hello_nonce_mismatch(self):
        Fake.mode = 'nonce'
        with self.assertRaises(ProtoError) as e:
            self.c.hello()
        self.assertEqual(e.exception.code, 'reply')

    def test_seq_rises(self):
        self.c.push(self.k, 'F1', 'prefs', {})
        s1 = Fake.last['seq']
        self.c.push(self.k, 'F1', 'prefs', {})
        self.assertGreater(Fake.last['seq'], s1)

    def test_reply_checks(self):
        for mode in ('unsigned', 'wrongkey', 'wrongre'):
            Fake.mode = mode
            with self.assertRaises(ProtoError, msg=mode) as e:
                self.c.push(self.k, 'F1', 'prefs', {})
            self.assertEqual(e.exception.code, 'reply', mode)

    def test_refusal_code(self):
        Fake.mode = 'claimed'
        with self.assertRaises(ProtoError) as e:
            self.c.push(self.k, 'F1', 'enroll', {'name': 'X'})
        self.assertEqual((e.exception.code, e.exception.status), ('claimed', 403))

    def test_no_build_key_cannot_push(self):
        c = Client('TestHost', '1', None, self.base)
        self.assertFalse(c.official)
        with self.assertRaises(ProtoError) as e:
            c.push(self.k, 'F1', 'prefs', {})
        self.assertEqual(e.exception.code, 'build')

    def test_http_refused_for_remote(self):
        with self.assertRaises(ProtoError):
            Client('TestHost', '1', None, 'http://example.com')


class Cmdr:
    def __init__(self, fid, name, cats):
        self.fid, self.name, self.cats = fid, name, cats

    def categories(self):
        return self.cats


class Host(Publisher):
    """A host with fixed commanders, as EDLD or the client would supply from their own state."""

    def __init__(self, settings, client, cmdrs):
        super().__init__(settings, client)
        self.mine = cmdrs
        self.polls = 0
        self.kept = []
        self.states = []

    def poll(self):
        self.polls += 1

    def commanders(self):
        return self.mine

    def presence_of(self, fid):
        return {'in_game': True, 'mode': 'Open'}

    def on_verified(self, fid, *kept):
        self.kept.append(fid)

    def on_state(self, state):
        self.states.append(state)


class TestPublisher(Served):
    def host(self, share=('cmdr',), presence=False):
        s = Settings(TMP / f'pub-{time.time_ns()}.json')
        p = s.prefs('F9')
        for c in share:
            p['share'][c] = True
        p['presence'] = presence
        s.set_prefs('F9', p)
        cats = {'identity': {'name': 'NINE'}, 'ranks': {'ranks': {'Combat': 3}}, 'fleet': {'ships': []}}
        return Host(s, self.client(), {'F9': Cmdr('F9', 'NINE', cats)})

    def kinds(self):
        return [e['kind'] for e in Fake.log]

    def test_enroll_prefs_then_only_shared(self):
        h = self.host()
        h.tick()
        self.assertEqual(self.kinds(), ['enroll', 'prefs', 'snapshot'])
        self.assertEqual(sorted(Fake.log[-1]['body']['categories']), ['identity', 'ranks'], 'fleet is not shared')
        self.assertEqual(Fake.log[0]['client']['name'], 'TestHost')
        self.assertEqual(h.polls, 1)
        self.assertEqual(h.settings.commander('F9')['pub_id'], 'k7q2m9xd4a')

    def test_unchanged_is_not_sent_again(self):
        h = self.host()
        h.tick()
        n = len(Fake.log)
        h.tick()
        self.assertEqual(len(Fake.log), n)
        h.mine['F9'].cats['ranks'] = {'ranks': {'Combat': 4}}
        h.tick()
        self.assertEqual(len(Fake.log), n, 'debounced')
        h.push_now()
        h.tick()
        self.assertEqual(list(Fake.log[-1]['body']['categories']), ['ranks'])

    def test_presence_from_the_host(self):
        h = self.host(presence=True)
        h.tick()
        self.assertIn('presence', self.kinds())
        self.assertEqual(h.snapshot()['commanders'][0]['in_game'], True)

    def test_nothing_shared_sends_nothing(self):
        h = self.host(share=())
        h.tick()
        self.assertEqual(self.kinds(), [])

    def test_paused_polls_but_sends_nothing(self):
        h = self.host()
        h.pause()
        h.tick()
        self.assertEqual((h.polls, self.kinds()), (1, []))
        h.halt()
        h.tick()
        self.assertEqual(h.polls, 1, 'stopped does not read')
        self.assertEqual(h.states, ['paused', 'stopped'])

    def test_verified_hook(self):
        h = self.host()
        r = h._rt('F9')
        r.vtoken = 'tok'
        r.verifier = 'v'
        r.vkeep = ({'access_token': 'tok'}, 'https://auth', 'cid', 'https://r')
        h._verify_step('F9', h.mine['F9'], r)
        self.assertEqual(Fake.log[-1]['kind'], 'verify-finish')
        self.assertEqual(h.kept, ['F9'])
        self.assertTrue(r.verified)

    def test_squadron_refresh_uses_host_token(self):
        h = self.host()
        h.frontier_token = lambda fid: 'host-token'
        r = h._rt('F9')
        r.verified = True
        r.note({'squadron_refresh': True})
        h._squadron_refresh('F9', r, keys.commander_key('F9'), time.time())
        self.assertEqual(Fake.log[-1]['body'], {'access_token': 'host-token', 'refresh': True})

    def squad_host(self, token='host-token'):
        h = self.host()
        h.frontier_token = lambda fid: token
        r = h._rt('F9')
        r.enrolled, r.verified = True, True
        r.prefs_sent = digest(h.settings.prefs('F9'))
        return h, r

    def test_events_read_and_journal_synced(self):
        h, r = self.squad_host()
        Fake.events = {'member_of': 4242, 'taking_part': True, 'sync': True, 'webhook': True,
                       'events': [{'id': 'e1', 'title': 'Rush'}]}
        Fake.more = [True, False]
        h.tick()
        self.assertEqual(self.kinds()[-2:], ['events', 'event-sync'])
        self.assertEqual(Fake.log[-1]['body'], {'access_token': 'host-token'})
        self.assertTrue(r.sync_more)
        r.sync_next = 0
        h.tick()
        self.assertEqual(self.kinds()[-2:], ['event-sync', 'events'], 'read again once the journal is done')
        self.assertEqual(h.events_of('F9')['events'][0]['title'], 'Rush')
        self.assertEqual(h.snapshot()['commanders'][0]['events']['member_of'], 4242)
        self.assertTrue(h.events_of('F9')['webhook'])
        n = len(Fake.log)
        h.tick()
        self.assertEqual(len(Fake.log), n, 'paced')

    def test_read_after_logout(self):
        h, r = self.squad_host()
        Fake.events = {'sync': True, 'events': [], 'journal': {'read_at': 1, 'next_at': None, 'failed_at': None, 'error': None}}
        playing = {'in_game': True}
        h.presence_of = lambda fid: dict(playing)
        r.in_game = True
        h.tick()
        self.assertEqual(self.kinds()[-3:], ['events', 'event-sync', 'events'])
        n = len(Fake.log)
        playing['in_game'] = False
        h.tick()
        self.assertNotIn('event-sync', self.kinds()[n:], 'not at once')
        self.assertGreater(r.sync_logout_at, time.time() + 250)
        r.sync_logout_at = time.time() - 1
        h.tick()
        self.assertEqual(Fake.log[-2]['kind'], 'event-sync')
        self.assertEqual(Fake.log[-2]['body'], {'access_token': 'host-token', 'after_logout': True})
        self.assertEqual(r.sync_logout_at, 0.0, 'once')

    def test_journal_line(self):
        now = 1_800_000_000
        hm = lambda t: time.strftime('%H:%M', time.localtime(t))
        base = {'events': {'sync': True}, 'events_note': None}
        self.assertIsNone(journal_line({'events': {'sync': False}}, now))
        self.assertEqual(journal_line(base, now), 'Journal not read yet')
        j = {'read_at': now - 600, 'next_at': now + 1200, 'failed_at': None, 'error': None}
        self.assertEqual(journal_line({**base, 'journal': j}, now), f'Journal read at {hm(now - 600)}, next at {hm(now + 1200)}')
        j = {**j, 'failed_at': now - 60, 'error': "Frontier's Companion service did not return the journal (HTTP 503)."}
        self.assertEqual(journal_line({**base, 'journal': j}, now),
                         f"Journal read failed at {hm(now - 60)}: Frontier's Companion service did not return the journal (HTTP 503).")
        self.assertEqual(journal_line({**base, 'journal': j, 'events_note': 'Sign in'}, now), 'Sign in')
        self.assertEqual(journal_line({'events': {'reconfirm': True}, 'events_note': 'Sign in'}, now), 'Sign in')

    def test_failed_read_brings_the_reason_back(self):
        h, r = self.squad_host()
        Fake.events = {'sync': True, 'events': []}
        Fake.sync_fail = {'code': 'upstream', 'message': 'HTTP 503', 'status': 424}
        h.tick()
        self.assertEqual(self.kinds()[-2:], ['events', 'event-sync'])
        self.assertLessEqual(r.events_next, time.time() + 5, 'events read again soon for the reason')
        self.assertGreater(r.sync_next, time.time() + 500)

    def test_no_token_no_sync(self):
        h, r = self.squad_host(token=None)
        Fake.events = {'sync': True, 'events': []}
        h.tick()
        self.assertNotIn('event-sync', self.kinds())
        self.assertIn('Sign in to Frontier', h.snapshot()['commanders'][0]['events_note'])

    def test_switched_off_reads_nothing(self):
        h, r = self.squad_host()
        p = h.settings.prefs('F9')
        p['events'] = False
        h.settings.set_prefs('F9', p)
        r.prefs_sent = digest(p)
        Fake.events = {'sync': True, 'events': []}
        h.tick()
        self.assertFalse({'events', 'event-sync'} & set(self.kinds()))

    def test_confirm_when_the_server_asks(self):
        h, r = self.squad_host()
        Fake.confirm_due = True
        Fake.confirm = {'confirmed': ['statistics', 'ranks'], 'unconfirmed': ['powerplay']}
        h.tick()
        self.assertEqual(self.kinds().count('confirm'), 1)
        self.assertEqual([e for e in Fake.log if e['kind'] == 'confirm'][0]['body'], {'access_token': 'host-token'})
        c = h.snapshot()['commanders'][0]
        self.assertEqual((c['confirmed']['confirmed'], c['confirmed']['unconfirmed']), (['statistics', 'ranks'], ['powerplay']))
        self.assertFalse(r.confirm_due)
        n = len(Fake.log)
        h.tick()
        self.assertNotIn('confirm', self.kinds()[n:], 'not asked again')

    def test_confirm_not_asked_or_no_token(self):
        h, r = self.squad_host()
        h.tick()
        self.assertNotIn('confirm', self.kinds(), 'the server did not ask')
        h, r = self.squad_host(token=None)
        Fake.confirm_due = True
        h.tick()
        self.assertNotIn('confirm', self.kinds())
        self.assertIn('Sign in to Frontier', h.snapshot()['commanders'][0]['confirm_note'])

    def test_confirm_after_login_and_logout(self):
        h, r = self.squad_host()
        h.tick()
        self.assertNotIn('confirm', self.kinds(), 'not asked, not due')
        now = time.time()
        playing = {'in_game': True}
        h.presence_of = lambda fid: dict(playing)
        r.in_game = False
        h._edges('F9', r, now)
        self.assertEqual(r.push_at, now + 45)
        self.assertEqual([t for t, _ in r.confirm_at], [now + 180])
        playing['in_game'] = False
        h._edges('F9', r, now + 900)
        self.assertEqual([t for t, _ in r.confirm_at], [now + 1200, now + 2100])
        h._confirm('F9', r, keys.commander_key('F9'), now + 1000)
        self.assertNotIn('confirm', self.kinds(), 'not yet')
        h._confirm('F9', r, keys.commander_key('F9'), now + 1200)
        self.assertEqual(self.kinds().count('confirm'), 1, 'pushed though no reply asked')
        self.assertEqual([t for t, _ in r.confirm_at], [now + 2100])

    def test_live_while_playing_when_sharing_what_it_serves(self):
        h, r = self.squad_host()
        now = time.time()
        r.in_game, r.marks = True, {'live': 'as at login'}
        p = h.settings.prefs('F9')
        p['share'].update(cmdr=False, fleet_carrier=False)
        h._live('F9', r, keys.commander_key('F9'), p, now)
        self.assertNotIn('live', self.kinds(), 'nothing shared that live serves')
        p['share']['fleet_carrier'] = True
        h._live('F9', r, keys.commander_key('F9'), p, now)
        self.assertEqual(self.kinds().count('live'), 1)
        self.assertEqual(r.live_next, now + 1800)
        h._live('F9', r, keys.commander_key('F9'), p, now + 10)
        self.assertEqual(self.kinds().count('live'), 1, 'not again so soon')
        r.marks['live'] = 'the carrier jumped'
        h._live('F9', r, keys.commander_key('F9'), p, now + 300)
        self.assertEqual(self.kinds().count('live'), 1, 'changed, but within ten minutes of the last read')
        h._live('F9', r, keys.commander_key('F9'), p, now + 600)
        self.assertEqual(self.kinds().count('live'), 2, 'changed: read again')

    def test_confirm_in_play_only_when_since_login_figures_changed(self):
        h, r = self.squad_host()
        now = time.time()
        r.in_game, r.confirm_at, r.confirm_next = True, [], 0.0
        r.marks = {'since': None}
        h._confirm('F9', r, keys.commander_key('F9'), now)
        self.assertNotIn('confirm', self.kinds(), 'nothing since login')
        r.marks = {'since': 'a'}
        h._confirm('F9', r, keys.commander_key('F9'), now)
        self.assertEqual(self.kinds().count('confirm'), 1)
        h._confirm('F9', r, keys.commander_key('F9'), now + 1000)
        self.assertEqual(self.kinds().count('confirm'), 1, 'unchanged since the last check')
        r.marks = {'since': 'b'}
        h._confirm('F9', r, keys.commander_key('F9'), now + 600)
        self.assertEqual(self.kinds().count('confirm'), 1, 'changed, but within fifteen minutes')
        h._confirm('F9', r, keys.commander_key('F9'), now + 1000)
        self.assertEqual(self.kinds().count('confirm'), 2)

    def test_confirm_refusals(self):
        h, r = self.squad_host()
        r.confirm_due = True
        now = time.time()
        Fake.confirm = {'code': 'rate', 'message': 'later', 'retry_after': 120, 'status': 429}
        r.confirm_at = [(0.0, True)]
        h._confirm('F9', r, keys.commander_key('F9'), now)
        self.assertAlmostEqual(r.confirm_next, now + 120, delta=1)
        self.assertIsNone(r.confirm_note)
        Fake.confirm = {'code': 'upstream', 'message': 'refused', 'signin': True, 'status': 424}
        r.confirm_at = [(0.0, True)]
        h._confirm('F9', r, keys.commander_key('F9'), r.confirm_next)
        self.assertIn('sign in to Frontier again', r.confirm_note)
        Fake.confirm = {'code': 'different-commander', 'message': 'other', 'status': 409}
        r.confirm_at = [(0.0, True)]
        h._confirm('F9', r, keys.commander_key('F9'), r.confirm_next)
        self.assertEqual(r.confirm_note, 'The Frontier sign-in is for another commander.')
        Fake.confirm = {'code': 'upstream', 'message': 'HTTP 500', 'status': 424}
        r.confirm_note = None
        t = r.confirm_next
        r.confirm_at = [(0.0, True)]
        h._confirm('F9', r, keys.commander_key('F9'), t)
        self.assertEqual((r.confirm_note, r.confirm_next), (None, t + 600), 'Frontier down: try later, nothing to say')

    def test_verified_from_the_host_sign_in(self):
        h = self.host()
        h.frontier_token = lambda fid: 'host-token'
        h.tick()
        kinds = self.kinds()
        self.assertIn('verify-finish', kinds, 'enrolled, not verified, a sign-in at hand: verified without the player')
        vf = [e for e in Fake.log if e['kind'] == 'verify-finish'][0]
        self.assertEqual(vf['body'], {'access_token': 'host-token', 'direct': True})
        self.assertTrue(h.rt['F9'].verified)
        n = len(Fake.log)
        h.tick()
        self.assertNotIn('verify-finish', self.kinds()[n:], 'once')

    def test_squad_goals_alone_enroll_with_a_sign_in(self):
        h = self.host(share=())
        h.tick()
        self.assertNotIn('enroll', self.kinds(), 'nothing shared, no sign-in: nothing to enroll for')
        h.frontier_token = lambda fid: 'tok'
        h.tick()
        self.assertEqual(self.kinds()[0], 'enroll', 'taking part in Squad Goals needs it')
        self.assertIn('verify-finish', self.kinds())
        off = self.host(share=())
        p = off.settings.prefs('F9')
        p['events'] = False
        off.settings.set_prefs('F9', p)
        off.frontier_token = lambda fid: 'tok'
        n = len(Fake.log)
        off.tick()
        self.assertEqual(Fake.log[n:], [], 'not taking part either: still nothing')

    def test_no_sign_in_no_auto_verify(self):
        h = self.host()
        h.tick()
        self.assertNotIn('verify-finish', self.kinds())
        self.assertLessEqual(h.rt['F9'].auto_verify_next - time.time(), 61, 'a sign-in made later is picked up soon')
        with self.assertRaises(ProtoError) as e:
            h.verify_with_token('F9')
        self.assertEqual(e.exception.code, 'signin')
        h.frontier_token = lambda fid: 'tok'
        h.auto_verify = False
        h.rt['F9'].auto_verify_next = 0
        h.tick()
        self.assertNotIn('verify-finish', self.kinds(), 'a host can leave it to the player')
        h.verify_with_token('F9')
        self.assertEqual(Fake.log[-1]['kind'], 'verify-finish')
        self.assertTrue(h.rt['F9'].verified)

    def test_leader_and_invite_calls(self):
        h, r = self.squad_host()
        h.event_admin('F9', 'invite', id='e1', kind='general')
        self.assertEqual(Fake.log[-1]['kind'], 'event-admin')
        self.assertEqual(Fake.log[-1]['body'], {'action': 'invite', 'id': 'e1', 'kind': 'general'})
        h.event_join('F9', 'ABCD-EFGH-JKLM')
        self.assertEqual((Fake.log[-1]['kind'], Fake.log[-1]['body']), ('event-join', {'code': 'ABCD-EFGH-JKLM'}))

    def test_maintenance_backoff(self):
        h = self.host()
        now = time.time()
        h._fail(ProtoError('maintenance', 'Back soon', 503, {'retry_after': 300}))
        self.assertTrue(h.status.startswith('Server maintenance; retrying in '))
        self.assertTrue(now + 305 <= h.backoff <= now + 361)


def replay(paths):
    """Events from journal files in order, routed by each file's Commander, as a host would feed them."""
    cm = {}
    for f in sorted(paths):
        fid = None
        for line in f.read_text(encoding='utf-8').splitlines():
            ev = json.loads(line)
            if ev['event'] in ('Commander', 'NewCommander'):
                fid = ev['FID']
            if fid and ev['event'] in EVENTS:
                cm.setdefault(fid, Commander(fid)).handle(ev)
    return cm


class TestState(unittest.TestCase):
    def setUp(self):
        self.cm = replay((ROOT / 'tests' / 'journals').glob('Journal.*.log'))

    def test_commanders_routed(self):
        self.assertEqual(sorted(self.cm), ['F1000001', 'F1000002'])

    def test_categories(self):
        cats = self.cm['F1000001'].categories()
        self.assertEqual(cats['identity'], {'name': 'ALPHA ONE'})
        self.assertEqual(cats['squadron']['rank_name'], 'Executive Director')
        self.assertEqual(cats['powerplay']['merits'], 1202899)
        ships = {s['id']: s for s in cats['fleet']['ships']}
        self.assertEqual(set(ships), {0, 3, 5}, 'taxi excluded')
        self.assertEqual(ships[0]['type_name'], 'Mandalay')
        engs = [m['eng'] for s in cats['fleet']['ships'] for m in s['modules'] if m['eng']]
        for e in engs:
            self.assertEqual(set(e), {'blueprint', 'level', 'quality', 'experimental', 'effect', 'mods'})
            self.assertIsInstance(e['mods'], list)

    def test_loadout_specs(self):
        """What the site needs to calculate a ship: power, priority, value, health, engineered values,
        and the ship's mass, fuel and value split, as the Loadout states them."""
        c = Commander('F1')
        c.handle(_ev('Commander', FID='F1', Name='X'))
        c.handle(_ev('Loadout', Ship='mediumsmuggler01', ShipID=52, ShipName='BAD PENNY', ShipIdent='CH-BP1',
                     HullValue=100, ModulesValue=1047219, HullHealth=1.0, UnladenMass=484.850006, CargoCapacity=272,
                     MaxJumpRange=44.589005, FuelCapacity={'Main': 32.0, 'Reserve': 0.63}, Rebuy=52361,
                     Modules=[{'Slot': 'LargeHardpoint1', 'Item': 'hpt_multicannon_gimbal_large', 'On': False,
                               'Priority': 2, 'AmmoInClip': 90, 'AmmoInHopper': 2100, 'Health': 1.0},
                              {'Slot': 'TinyHardpoint2', 'Item': 'hpt_scanjammer', 'On': True, 'Priority': 0,
                               'Health': 1.0, 'Value': 803469},
                              {'Slot': 'MainEngines', 'Item': 'int_engine_size6_class5', 'On': True, 'Priority': 0,
                               'Health': 1.0, 'Engineering': {
                                   'Engineer': 'Professor Palin', 'BlueprintName': 'Engine_Tuned', 'Level': 5,
                                   'Quality': 1.0, 'ExperimentalEffect': 'special_engine_cooled',
                                   'ExperimentalEffect_Localised': 'Thermal Spread',
                                   'Modifiers': [{'Label': 'Mass', 'Value': 42.0, 'OriginalValue': 40.0, 'LessIsGood': 1},
                                                 {'Label': 'DamageType', 'ValueStr': '$Thermal', 'LessIsGood': 0},
                                                 {'Label': 'EngineOptPerformance', 'Value': 128.0,
                                                  'OriginalValue': 100.0, 'LessIsGood': 0}]}}]))
        s = c.categories()['fleet']['ships'][0]
        self.assertEqual((s['hull_value'], s['modules_value'], s['mass'], s['fuel']),
                         (100, 1047219, 484.850006, [32.0, 0.63]))
        mc, jam, th = s['modules']
        self.assertEqual((mc['on'], mc['priority'], mc['value'], mc['health']), (False, 2, None, 1.0))
        self.assertEqual(jam['value'], 803469)
        self.assertEqual(th['eng']['mods'], [['Mass', 42.0, 40.0], ['EngineOptPerformance', 128.0, 100.0]],
                         'only the numeric values')

    def test_replaying_again_changes_nothing(self):
        """A host whose own startup replay repeats events already fed must end in the same state."""
        again = replay([*(ROOT / 'tests' / 'journals').glob('Journal.*.log')])
        newest = sorted((ROOT / 'tests' / 'journals').glob('Journal.*.log'))[-1]
        fid = None
        for line in newest.read_text(encoding='utf-8').splitlines():
            ev = json.loads(line)
            if ev['event'] in ('Commander', 'NewCommander'):
                fid = ev['FID']
            if fid and ev['event'] in EVENTS:
                again[fid].handle(ev)
        for fid in self.cm:
            self.assertEqual(again[fid].categories(), self.cm[fid].categories(), fid)

    def test_extra_keys_ignored(self):
        c = Commander('F1')
        c.handle({'timestamp': '2026-11-20T10:00:00Z', 'event': 'Commander', 'FID': 'F1', 'Name': 'X',
                  '_logtime': object()})
        self.assertEqual(c.categories()['identity'], {'name': 'X'})


def _ev(name, **kw):
    return {'timestamp': '2026-12-01T06:00:00Z', 'event': name, **kw}


P15 = {'SlotName': 'SecondaryWeapon', 'SuitModuleID': 1865593491362058, 'ModuleName': 'wpn_s_pistol_kinetic_sauto',
       'ModuleName_Localised': 'Karma P-15', 'Class': 1, 'WeaponMods': []}
APHELION = {'SlotName': 'PrimaryWeapon1', 'SuitModuleID': 1865594463282990, 'ModuleName': 'wpn_m_assaultrifle_laser_fauto',
            'ModuleName_Localised': 'TK Aphelion', 'Class': 1, 'WeaponMods': []}


class TestArmory(unittest.TestCase):
    """Suits, weapons and loadouts from journal shapes the game writes."""

    def setUp(self):
        self.c = c = Commander('F1')
        c.handle(_ev('SuitLoadout', SuitID=1865593491361964, SuitName='flightsuit', SuitName_Localised='Flight Suit',
                     SuitMods=[], LoadoutID=4293000000, LoadoutName='Default loadout', Modules=[P15]))
        c.handle(_ev('BuySuit', Name='UtilitySuit_Class3', Name_Localised='$UtilitySuit_Class1_Name;', Price=1,
                     SuitID=1882403110408494, SuitMods=[]))
        c.handle(_ev('BuyWeapon', Name='Wpn_M_AssaultRifle_Laser_FAuto', Name_Localised='TK Aphelion', Class=1, Price=1,
                     SuitModuleID=1865594463282990, WeaponMods=[]))
        c.handle(_ev('CreateSuitLoadout', SuitID=1882403110408494, SuitName='utilitysuit_class3',
                     SuitName_Localised='$UtilitySuit_Class1_Name;', SuitMods=['suit_quieterfootsteps'],
                     LoadoutID=4293000001, LoadoutName='DEFAULT', Modules=[APHELION, P15]))

    def test_built(self):
        a = self.c.categories()['armory']
        self.assertEqual([k['type'] for k in a['suits']], ['utilitysuit', 'flightsuit'], 'flight suit last')
        self.assertEqual(a['suits'][0]['class'], 3)
        self.assertIsNone(a['suits'][0]['name'], 'the placeholder is not a name')
        self.assertEqual(a['suits'][0]['mods'], ['suit_quieterfootsteps'])
        self.assertIsNone(a['suits'][1]['class'])
        self.assertEqual({w['name'] for w in a['weapons']}, {'Karma P-15', 'TK Aphelion'})
        self.assertEqual(a['current'], 4293000000, 'creating a loadout does not switch to it')
        lo = {x['id']: x for x in a['loadouts']}[4293000001]
        self.assertEqual(lo['slots'], [{'slot': 'PrimaryWeapon1', 'weapon': 1865594463282990},
                                       {'slot': 'SecondaryWeapon', 'weapon': 1865593491362058}])
        self.assertIn('BuySuit', EVENTS)

    def test_changes(self):
        c = self.c
        c.handle(_ev('SwitchSuitLoadout', SuitID=1882403110408494, SuitName='utilitysuit_class3', SuitMods=['suit_quieterfootsteps'],
                     LoadoutID=4293000001, LoadoutName='DEFAULT', Modules=[APHELION, P15]))
        c.handle(_ev('RenameSuitLoadout', SuitID=1882403110408494, SuitName='utilitysuit_class3', LoadoutID=4293000001,
                     LoadoutName='NINJA PLEASE'))
        c.handle(_ev('UpgradeWeapon', Name='wpn_m_assaultrifle_laser_fauto', Name_Localised='TK Aphelion', Class=2,
                     SuitModuleID=1865594463282990))
        c.handle(_ev('UpgradeSuit', Name='utilitysuit_class3', SuitID=1882403110408494, Class=4))
        c.handle(_ev('LoadoutRemoveModule', LoadoutName='NINJA PLEASE', SuitID=1882403110408494, LoadoutID=4293000001,
                     SlotName='SecondaryWeapon', SuitModuleID=1865593491362058))
        a = c.categories()['armory']
        lo = {x['id']: x for x in a['loadouts']}[4293000001]
        self.assertEqual((a['current'], lo['name']), (4293000001, 'NINJA PLEASE'))
        self.assertEqual([s['slot'] for s in lo['slots']], ['PrimaryWeapon1'])
        self.assertEqual({w['id']: w['class'] for w in a['weapons']}[1865594463282990], 2)
        self.assertEqual(a['suits'][0]['class'], 4)
        c.handle(_ev('SellWeapon', Name='wpn_m_assaultrifle_laser_fauto', Class=2, WeaponMods=[], Price=1,
                     SuitModuleID=1865594463282990))
        c.handle(_ev('SellSuit', SuitID=1882403110408494, SuitMods=[], Name='utilitysuit_class3', Price=1))
        a = c.categories()['armory']
        self.assertEqual([k['type'] for k in a['suits']], ['flightsuit'])
        self.assertEqual([lo['id'] for lo in a['loadouts']], [4293000000], "a sold suit's loadouts go with it")
        self.assertIsNone(a['current'])
        self.assertEqual([w['id'] for w in a['weapons']], [1865593491362058])

    def test_label(self):
        from edcmdr_core.settings import LABELS
        self.assertIn('armory', spec.SHAREABLE)
        self.assertEqual(LABELS['armory'], 'Armory')
        from edcmdr_core.settings import HELP
        names = [LABELS[f] for f in spec.SHAREABLE if f != 'presence']
        self.assertEqual(names, sorted(names, key=str.lower), 'listed in alphabetical order')
        self.assertEqual(spec.SHAREABLE[-1], 'presence')
        self.assertEqual(set(HELP), set(spec.SHAREABLE))


class TestFrontier(unittest.TestCase):
    def test_reminders(self):
        from edcmdr_core.frontier import DAY, signin_notice
        now = 1_800_000_000
        self.assertIsNone(signin_notice(now - 10 * DAY, None, now))
        self.assertIn('about 4 days', signin_notice(now - 26 * DAY, None, now))
        self.assertIn('in 1 day', signin_notice(now - 28.5 * DAY, None, now))
        self.assertIn('today', signin_notice(now - 31 * DAY, None, now))
        self.assertIn('has ended', signin_notice(None, now - DAY, now))
        self.assertIsNone(signin_notice(None, None, now), 'an older sign-in with no date: nothing to say yet')


class TestLock(unittest.TestCase):
    def test_one_publisher(self):
        a, b = PublisherLock(TMP / 'p.lock'), PublisherLock(TMP / 'p.lock')
        self.assertTrue(a.acquire())
        if os.name != 'nt':
            self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()


if __name__ == '__main__':
    unittest.main()
