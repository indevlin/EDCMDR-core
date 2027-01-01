"""The publisher: enrolls, verifies and pushes each commander's shared categories, on its own thread.

A host subclasses Publisher and supplies its commanders: poll() reads whatever the host reads, commanders()
returns views with fid, name and categories(), presence_of(fid) gives the presence body. Optional hooks:
frontier_token(fid), on_verified(), on_state(), on_shutdown(), update_available(). The UI calls the public
methods and listens through on_change; nothing here imports Qt.

Squad Goals: for a verified commander taking part, the engine reads their events every EVENTS_EVERY and, while
one is open or settling and frontier_token(fid) gives a token, has the server read Frontier's journal
(event-sync) every SYNC_EVERY, and once more SYNC_AFTER_LOGOUT after a logout. events_of(fid) is the last reply;
event_admin() and event_join() are the leader's and an invitee's calls. journal_line() words where the reads stand
(the last, the next, or why the last failed) for hosts to show.

Cadence: a category goes out when it changes, at most every DEBOUNCE seconds, and at once LOGIN_SETTLE seconds after
the game is loaded and when it is left (presence_of(fid) in_game: login and logout). What the journal shows is on
the site within minutes; what Frontier confirms follows on a schedule that keeps its reads few.

Confirmation: the engine pushes confirm with frontier_token(fid) and the server checks the figures it holds against
Frontier's journal: once at start when a reply carries confirm, CONFIRM_LOGIN seconds after a login, every
CONFIRM_PLAY in game while the since-login figures have changed since the last check, and CONFIRM_LOGOUT seconds
after a logout (Frontier's copy comes in late). snapshot() gives confirmed and confirm_note.

Live: for a verified commander sharing CMDR PII or a fleet carrier, the engine pushes live with frontier_token(fid)
at login, when the journal shows the carrier or the ranks changed (no sooner than LIVE_GAP after the last), every
LIVE_EVERY in game regardless, and once after logout; the server reads Frontier's live profile and fleet carrier
with it (Live.php).

One sign-in: with auto_verify on (the default), an enrolled commander who is not verified yet is verified
with frontier_token(fid), the host's own Frontier sign-in, with no browser (verify-finish, direct).
verify_with_token() does the same on request, and also takes over a commander another installation holds.
"""
import hashlib
import json
import logging
import random
import secrets
import threading
import time
from typing import Callable

from typing import Mapping, Protocol

from . import keys, sharing
from .proto import Client, ProtoError, describe
from .settings import Settings
from .single import PublisherLock
from .spec import SPEC

log = logging.getLogger('edcmdr')


class View(Protocol):
    fid: str
    name: str

    def categories(self) -> dict: ...

TICK = 1.0
DEBOUNCE = 120
LOGIN_SETTLE = 45
PRESENCE_EVERY = 120
HELLO_EVERY = 6 * 3600
VERIFY_POLL = 4
TRANSIENT = ('net', 'reply', 'rate', 'maintenance', 'clock', 'server', 'replay')
VERIFY_NOTE = 600
REFRESH_EVERY = 6 * 3600
BACKOFF_MIN, BACKOFF_MAX = 30, 900
EVENTS_EVERY = 900
AUTO_VERIFY_EVERY = 6 * 3600
SYNC_EVERY = int(SPEC.get('event_limits', {}).get('sync_gap_s', 1800))
#: Seconds after a logout at which the journal is read once more (event-sync with after_logout).
SYNC_AFTER_LOGOUT = int(SPEC.get('event_limits', {}).get('sync_logout_gap_s', 300))
#: Seconds between confirm pushes when the server gives no wait.
CONFIRM_EVERY = 1800
#: Seconds after a login, and after a logout, at which figures are confirmed.
CONFIRM_LOGIN = (180,)
CONFIRM_LOGOUT = (300, 1200)
CONFIRM_PLAY = 900
LIVE_GAP = 600
LIVE_EVERY = 1800
LIVE_AFTER_LOGOUT = 120
#: Switches whose data the live push serves.
LIVE_SWITCHES = ('cmdr', 'fleet_carrier')


def journal_line(c: dict, now: float | None = None) -> str | None:
    """One line on a commander's journal reads from snapshot(), for hosts to show; None while nothing needs them."""
    if c.get('events_note'):
        return c['events_note']
    if not (c.get('events') or {}).get('sync'):
        return None
    j = c.get('journal') or {}
    hm = lambda t: time.strftime('%H:%M', time.localtime(t))
    now = time.time() if now is None else now
    read, failed = j.get('read_at'), j.get('failed_at')
    if failed and j.get('error') and (not read or failed >= read):
        return f"Journal read failed at {hm(failed)}: {j['error']}"
    if not read:
        return 'Journal not read yet'
    nxt = j.get('next_at')
    return f"Journal read at {hm(read)}" + (f", next at {hm(nxt)}" if nxt and nxt > now else ', next due now')


def digest(v) -> str:
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Runtime:
    """What the engine knows about one commander's link to EDCMDR."""

    def __init__(self):
        self.enrolled = False
        self.verified = False
        self.pub_id: str | None = None
        self.blocked: str | None = None
        self.blocked_until = 0.0
        self.prefs_sent: str | None = None
        self.sent: dict[str, str] = {}
        self.next_ok: dict[str, float] = {}
        self.presence_sent: tuple[str, float] = ('', 0.0)
        self.last_push = 0.0
        self.error: str | None = None
        self.verify_until = 0.0
        self.verify_next = 0.0
        self.verifier: str | None = None
        self.vtoken: str | None = None
        self.vkeep: tuple | None = None
        self.verify_note: tuple[str, float] | None = None
        self.leader_of: int | None = None
        self.leader_squadron: dict | None = None
        self.sq_refresh = False
        self.sq_refresh_next = 0.0
        self.sq_stale = False
        self.events: dict | None = None
        self.events_next = 0.0
        self.sync_next = 0.0
        self.sync_more = False
        self.sync_note: str | None = None
        self.sync_at = 0.0
        #: When to read the journal once after a logout; 0 for none.
        self.sync_logout_at = 0.0
        self.auto_verify_next = 0.0
        self.confirm_due = False
        self.confirm_next = 0.0
        self.confirm_note: str | None = None
        self.confirmed: dict | None = None
        #: (when, whether to push though no reply asked): at start only when asked.
        self.confirm_at: list[tuple[float, bool]] = [(0.0, False)]
        self.in_game: bool | None = None
        self.push_at = 0.0
        self.live_next = 0.0
        self.live: dict | None = None
        #: Digests of what was last sent: since-login figures, and carrier and ranks (what live reads).
        self.marks: dict[str, str] = {}
        self.confirmed_mark: str | None = None
        self.confirm_play_next = 0.0
        self.live_mark: str | None = None
        self.live_last = 0.0

    def note(self, j: dict) -> dict:
        """Take verified and leader_of from a reply that carries them."""
        if 'verified' in j:
            self.verified = bool(j['verified'])
        if 'confirm' in j:
            self.confirm_due = bool(j['confirm'])
        if 'squadron_refresh' in j:
            self.sq_refresh = bool(j['squadron_refresh'])
            if not self.sq_refresh:
                self.sq_stale = False
        if 'leader_of' in j:
            self.leader_of = j['leader_of'] if isinstance(j['leader_of'], int) else None
            sq = j.get('leader_squadron')
            self.leader_squadron = sq if self.leader_of is not None and isinstance(sq, dict) and sq.get('id') == self.leader_of else None
        return j


class Publisher:
    def __init__(self, settings: Settings, client: Client, start_paused: bool = False):
        self.settings = settings
        self.client = client
        self.rt: dict[str, Runtime] = {}
        self.state = 'paused' if start_paused else 'running'
        self.status = 'Starting'
        self.server: dict | None = None
        self.hello_at = 0.0
        self.backoff = 0.0
        self.backoff_step = BACKOFF_MIN
        self.force = False
        self.lock = threading.RLock()
        self.listeners: list[Callable[[], None]] = []
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.publisher = PublisherLock()
        # A Frontier access token for a commander, or None: the host's kept Frontier sign-in, if it keeps one.
        self.frontier_token: Callable[[str], str | None] = lambda fid: None
        # Verify a commander from frontier_token() without the player, once enrolled.
        self.auto_verify = True
        self.standby_at = 0.0

    # ── what the host supplies ──────────────────────────────────────────────
    def poll(self) -> None:
        """Read whatever the host reads (journals); called under the lock each tick unless stopped."""

    def commanders(self) -> Mapping[str, View]:
        raise NotImplementedError

    def presence_of(self, fid: str) -> dict:
        """The presence body: at least in_game."""
        return {'in_game': False}

    def on_verified(self, fid: str, tokens: dict, token_url: str, client_id: str, redirect_uri: str) -> None:
        """Verification finished; Frontier's tokens are about to be dropped unless the host keeps them."""

    def on_state(self, state: str) -> None:
        """running, paused or stopped."""

    def on_shutdown(self) -> None:
        pass

    def update_available(self) -> str:
        """A newer host build to tell the player about, or ''."""
        return ''

    @property
    def cmdrs(self) -> Mapping[str, View]:
        return self.commanders()

    # ── control ─────────────────────────────────────────────────────────────
    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name='edcmdr-engine', daemon=True)
        self.thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        self._wake.set()
        if self.thread:
            self.thread.join(5)
        self.publisher.release()
        self.on_shutdown()

    def pause(self) -> None:
        self._set_state('paused')

    def halt(self) -> None:
        self._set_state('stopped')

    def resume(self) -> None:
        self._set_state('running')

    def push_now(self) -> None:
        with self.lock:
            self.force = True
            self.backoff = 0
            for r in self.rt.values():
                r.blocked_until = 0
        self._wake.set()

    def _set_state(self, s: str) -> None:
        with self.lock:
            self.state = s
        self.on_state(s)
        self._notify()
        self._wake.set()

    def set_prefs(self, fid: str, prefs: dict) -> None:
        self.settings.set_prefs(fid, prefs)
        with self.lock:
            r = self._rt(fid)
            r.sent.clear()
            r.next_ok.clear()
            r.presence_sent = ('', 0.0)
        self._wake.set()

    def verify_start(self, fid: str) -> dict:
        """Ask the server for a verification link; the engine then finishes it once the browser is back.

        The PKCE verifier is made and kept here, in memory; the server gets only its challenge."""
        with self.lock:
            c = self.cmdrs.get(fid)
            name = c.name if c else self.settings.commander(fid).get('name', '')
        verifier = keys.b64u(secrets.token_bytes(48))
        challenge = keys.b64u(hashlib.sha256(verifier.encode()).digest())
        j = self.client.push(keys.commander_key(fid), fid, 'verify-start', {'name': name, 'challenge': challenge})
        with self.lock:
            r = self._rt(fid)
            r.blocked, r.blocked_until = None, 0.0
            r.verifier, r.vtoken = verifier, None
            r.verify_note = ("Verifying: sign in on Frontier's site", time.time() + VERIFY_NOTE)
            r.verify_until = float(j.get('expires') or time.time() + 600)
            r.verify_next = time.time() + VERIFY_POLL
        self._wake.set()
        return {'url': j.get('url', ''), 'code': j.get('code', '')}

    def _verify_step(self, fid: str, c: View, r: Runtime) -> None:
        """Poll for Frontier's code, exchange it here, hand the token to the server once."""
        key = keys.commander_key(fid)
        try:
            if r.vtoken is None:
                p = self.client.push(key, fid, 'verify-poll', {})
                st = p.get('state')
                if st == 'waiting':
                    return
                if st != 'ready':
                    self._verify_end(r, {'cancelled': "it was cancelled on Frontier's site.",
                                         'expired': 'the link expired; press Verify again.'}.get(
                                             st, 'press Verify again.'))
                    return
                r.verify_note = ('Verifying: finishing with Frontier', time.time() + VERIFY_NOTE)
                url = str(p.get('token_url', ''))
                tokens = self.client.frontier_tokens(url, {
                    'grant_type': 'authorization_code', 'client_id': p.get('client_id', ''), 'code': p.get('code', ''),
                    'code_verifier': r.verifier, 'redirect_uri': p.get('redirect_uri', '')})
                r.vtoken = tokens['access_token']
                r.vkeep = (tokens, url, str(p.get('client_id', '')), str(p.get('redirect_uri', '')))
            j = self.client.push(key, fid, 'verify-finish', {'access_token': r.vtoken})
        except ProtoError as e:
            if e.code == 'upstream':
                r.verify_note = (f'Verifying: {e} Retrying.', time.time() + VERIFY_NOTE)
                return
            if e.code in TRANSIENT:
                raise
            self._verify_end(r, str(e))
            return
        if r.vkeep:
            self.on_verified(fid, *r.vkeep)
        self._verify_end(r, None)
        r.enrolled, r.verified = True, True
        r.pub_id = j.get('pub_id') or r.pub_id
        r.note(j)
        r.blocked, r.blocked_until = None, 0.0
        r.prefs_sent = None
        r.sent.clear()
        self.settings.set_commander(fid, pub_id=r.pub_id, name=c.name)

    def verify_with_token(self, fid: str) -> dict:
        """Verify with the host's own Frontier sign-in (frontier_token): no browser, no second sign-in. Takes the
        commander over from any other installation, as verifying does. ProtoError('signin') without one."""
        token = self.frontier_token(fid)
        if not token:
            raise ProtoError('signin', 'Sign in to Frontier first.')
        with self.lock:
            c = self.cmdrs.get(fid)
            j = self.client.push(keys.commander_key(fid), fid, 'verify-finish', {'access_token': token, 'direct': True})
            r = self._rt(fid)
            self._verified(fid, c.name if c else j.get('name', ''), r, j)
        self._notify()
        self._wake.set()
        return j

    def _verified(self, fid: str, name: str, r: Runtime, j: dict) -> None:
        r.enrolled, r.verified = True, True
        r.pub_id = j.get('pub_id') or r.pub_id
        r.note(j)
        r.blocked, r.blocked_until = None, 0.0
        r.prefs_sent = None
        r.sent.clear()
        r.events_next = 0.0
        self.settings.set_commander(fid, pub_id=r.pub_id, name=name or j.get('name', ''))

    def _auto_verify(self, fid: str, c: View, r: Runtime, now: float) -> None:
        """Enrolled, not verified, and the host holds a Frontier sign-in: verify with it."""
        if not self.auto_verify or r.verified or not r.enrolled or r.verifier or now < r.auto_verify_next:
            return
        token = self.frontier_token(fid)
        if not token:
            r.auto_verify_next = now + 60        # signed in later: verified within a minute
            return
        r.auto_verify_next = now + AUTO_VERIFY_EVERY
        try:
            j = self.client.push(keys.commander_key(fid), fid, 'verify-finish', {'access_token': token, 'direct': True})
        except ProtoError as e:
            if e.code in TRANSIENT or e.code == 'upstream':
                r.auto_verify_next = now + 600
            log.info('verify from the Frontier sign-in: %s (%s)', e, e.code)
            return
        self._verified(fid, c.name, r, j)
        self._notify()

    @staticmethod
    def _verify_end(r: Runtime, why: str | None) -> None:
        r.verify_until, r.verifier, r.vtoken, r.vkeep = 0.0, None, None, None
        r.verify_note = (f'Verification failed: {why}', time.time() + VERIFY_NOTE) if why else None

    def _ensure_enrolled(self, fid: str) -> None:
        """Enroll and send prefs now, ahead of a one-off push from the UI."""
        key = keys.commander_key(fid)
        r = self._rt(fid)
        name = self.cmdrs[fid].name if fid in self.cmdrs else self.settings.commander(fid).get('name', '')
        if not r.enrolled:
            j = self.client.push(key, fid, 'enroll', {'name': name})
            r.enrolled, r.verified = True, bool(j.get('verified'))
            r.pub_id = j.get('pub_id') or r.pub_id
        prefs = self.settings.prefs(fid)
        if r.prefs_sent != digest(prefs):
            r.note(self.client.push(key, fid, 'prefs', prefs))
            r.prefs_sent = digest(prefs)

    def push_portrait(self, fid: str, jpeg: bytes) -> str:
        """Send a Codex screenshot (already JPEG); returns the portrait's path on the site."""
        import base64
        with self.lock:
            self._ensure_enrolled(fid)
            r = self._rt(fid)
            j = r.note(self.client.push(keys.commander_key(fid), fid, 'portrait',
                                        {'image': base64.b64encode(jpeg).decode()}))
        if j.get('refused'):
            raise ProtoError('refused', 'Portrait sharing is switched off for this commander.')
        self._notify()
        return str(j.get('portrait', ''))

    def save_squadron(self, fid: str, details: dict, squadron_id: int) -> dict:
        """Save the details of the squadron this commander leads; the server refuses any other squadron."""
        with self.lock:
            self._ensure_enrolled(fid)
            r = self._rt(fid)
            try:
                j = r.note(self.client.push(keys.commander_key(fid), fid, 'squadron', dict(details, squadron_id=squadron_id)))
            except ProtoError as e:
                if e.code == 'not-leader':
                    r.leader_of, r.leader_squadron = None, None
                    self._notify()
                raise
        self.settings.set_commander(fid, squadron_details=dict(details, squadron_id=squadron_id))
        return j

    # ── Squad Goals ─────────────────────────────────────────────────────────
    def events_of(self, fid: str) -> dict | None:
        """The last events reply for this commander (member_of, leads, taking_part, events…), or None."""
        with self.lock:
            r = self.rt.get(fid)
            return r.events if r else None

    def refresh_events(self, fid: str) -> dict:
        """Read this commander's events now."""
        with self.lock:
            self._ensure_enrolled(fid)
            j = self._read_events(fid, self._rt(fid), keys.commander_key(fid), time.time())
        self._notify()
        return j

    def event_admin(self, fid: str, action: str, **body) -> dict:
        """A leader's action: save, close, finalize, cancel, invite, remove, restore, webhook (see PROTOCOL)."""
        with self.lock:
            self._ensure_enrolled(fid)
            r = self._rt(fid)
            try:
                j = r.note(self.client.push(keys.commander_key(fid), fid, 'event-admin', dict(body, action=action)))
            except ProtoError as e:
                log.warning('event-admin %s refused: %s', action, describe(e))
                raise
            r.events_next = 0.0
        self._wake.set()
        return j

    def event_join(self, fid: str, code: str) -> dict:
        """Redeem an invitation code."""
        with self.lock:
            self._ensure_enrolled(fid)
            r = self._rt(fid)
            try:
                j = r.note(self.client.push(keys.commander_key(fid), fid, 'event-join', {'code': code}))
            except ProtoError as e:
                log.warning('event-join refused: %s', describe(e))
                raise
            r.events_next, r.sync_next = 0.0, 0.0
        self._wake.set()
        return j

    def sync_events_now(self, fid: str) -> None:
        """Read events and Frontier's journal on the next tick, if the server's pacing allows."""
        with self.lock:
            r = self._rt(fid)
            r.events_next, r.sync_next = 0.0, 0.0
        self._wake.set()

    def _read_events(self, fid: str, r: Runtime, key, now: float) -> dict:
        j = r.note(self.client.push(key, fid, 'events', {}))
        r.events = {k: j.get(k) for k in ('member_of', 'leads', 'reconfirm', 'taking_part', 'sync', 'events',
                                         'webhook', 'journal')}
        r.events_next = now + EVENTS_EVERY
        return j

    def _squad(self, fid: str, r: Runtime, key, prefs: dict, now: float) -> None:
        """Keep this commander's events current and, while one needs it, Frontier's journal read."""
        if not r.verified or not prefs.get('events', True):
            if r.events is not None and not prefs.get('events', True):
                r.events = None
            return
        try:
            if now >= r.events_next:
                self._read_events(fid, r, key, now)
            ev = r.events or {}
            logout = bool(r.sync_logout_at) and now >= r.sync_logout_at
            if not (ev.get('sync') or ev.get('reconfirm')) or (now < r.sync_next and not logout):
                return
            r.sync_logout_at = 0.0
            token = self.frontier_token(fid)
            if not token:
                r.sync_note = 'Sign in to Frontier to have your journal read for Squad Goals and contests.'
                r.sync_next = now + 600
                return
            body = {'access_token': token}
            if logout:
                body['after_logout'] = True
            j = self.client.push(key, fid, 'event-sync', body)
            r.sync_note, r.sync_at = None, now
            r.sync_more = bool(j.get('more'))
            r.sync_next = now + (5 if r.sync_more else SYNC_EVERY)
            if not r.sync_more:
                self._read_events(fid, r, key, now)
        except ProtoError as e:
            if e.code == 'rate':
                wait = e.extra.get('retry_after')
                r.sync_next = now + (wait if isinstance(wait, int) else SYNC_EVERY)
                return
            if e.code == 'upstream' and e.extra.get('signin'):
                r.sync_note = 'Frontier refused the sign-in: sign in to Frontier again to have your journal read.'
                r.sync_next = now + 600
                return
            if e.code in ('net', 'reply', 'server', 'maintenance', 'upstream'):
                # The server keeps why the read failed; the events reply brings it back.
                r.sync_next = now + 600
                r.events_next = min(r.events_next, now + 5)
                log.warning('journal read: %s', describe(e))
                return
            if e.code == 'frontier':
                r.sync_note = 'Frontier refused the sign-in: sign in to Frontier again to have your journal read.'
            elif e.code == 'different-commander':
                r.sync_note = 'The Frontier sign-in is for another commander.'
            else:
                r.sync_note = str(e)
            r.sync_next = now + SYNC_EVERY
            log.warning('squad goals sync: %s', describe(e))

    def _confirm(self, fid: str, r: Runtime, key, now: float) -> None:
        """At a time set for it (start, after login, after logout), hand the server a Frontier token to check the
        figures it has against Frontier's journal; the one at start only when a reply asked."""
        if r.in_game and now >= r.confirm_play_next and r.marks.get('since') not in (None, r.confirmed_mark) \
                and not any(t[0] <= now + CONFIRM_PLAY for t in r.confirm_at):
            r.confirm_at.append((now, True))
        due = [t for t in r.confirm_at if t[0] <= now]
        if not r.verified or not due or now < r.confirm_next:
            return
        if not r.confirm_due and not any(must for _, must in due):
            r.confirm_at = [t for t in r.confirm_at if t[0] > now]
            return
        token = self.frontier_token(fid)
        if not token:
            r.confirm_note = 'Sign in to Frontier to have your figures confirmed.'
            r.confirm_next = now + 600
            return
        try:
            mark = r.marks.get('since')
            j = r.note(self.client.push(key, fid, 'confirm', {'access_token': token}))
            r.confirmed_mark, r.confirm_play_next = mark, now + CONFIRM_PLAY
            r.confirm_at = [t for t in r.confirm_at if t[0] > now]
            r.confirm_note = None
            r.confirm_next = now + 60
            if j.get('checked'):
                r.confirmed = {'at': now, 'confirmed': list(j.get('confirmed') or []),
                               'unconfirmed': list(j.get('unconfirmed') or [])}
        except ProtoError as e:
            if e.code == 'rate':
                wait = e.extra.get('retry_after')
                r.confirm_next = now + (wait if isinstance(wait, int) else CONFIRM_EVERY)
                return
            if e.code == 'upstream' and e.extra.get('signin'):
                r.confirm_note = 'Frontier refused the sign-in: sign in to Frontier again to have your figures confirmed.'
            elif e.code in ('net', 'reply', 'server', 'maintenance', 'upstream'):
                r.confirm_next = now + 600
                return
            elif e.code == 'frontier':
                r.confirm_note = 'Frontier refused the sign-in: sign in to Frontier again to have your figures confirmed.'
            elif e.code == 'different-commander':
                r.confirm_note = 'The Frontier sign-in is for another commander.'
            else:
                r.confirm_note = str(e)
            r.confirm_at = [t for t in r.confirm_at if t[0] > now]
            r.confirm_next = now + CONFIRM_EVERY
            log.warning('confirm: %s', describe(e))

    def _live(self, fid: str, r: Runtime, key, prefs: dict, now: float) -> None:
        """Have the server read Frontier's live profile and fleet carrier: at login, when the journal shows the carrier
        or ranks changed (LIVE_GAP apart), every LIVE_EVERY in game, and once after logout."""
        if not r.verified or not any(prefs['share'].get(f) for f in LIVE_SWITCHES):
            return
        changed = r.in_game and r.live_mark is not None and r.marks.get('live') != r.live_mark
        if changed and now >= r.live_last + LIVE_GAP:
            r.live_next = min(r.live_next, now)
        if now < r.live_next:
            return
        if not r.in_game and r.live_next == 0.0:
            return
        token = self.frontier_token(fid)
        if not token:
            r.live_next = now + LIVE_EVERY
            return
        try:
            r.live_mark, r.live_last = r.marks.get('live'), now
            j = r.note(self.client.push(key, fid, 'live', {'access_token': token}))
            r.live = {'at': now, **{k: j.get(k) for k in ('ranks', 'carrier') if k in j}}
            r.live_next = now + LIVE_EVERY if r.in_game else float('inf')
        except ProtoError as e:
            wait = e.extra.get('retry_after')
            if e.code == 'rate' and isinstance(wait, int):
                r.live_next = now + wait
            elif e.code in ('kind', 'not-implemented', 'version'):
                r.live_next = now + 6 * 3600
            else:
                r.live_next = now + LIVE_EVERY
            log.info('live: %s', describe(e))

    def forget(self, fid: str) -> str | None:
        """Ask the server to delete this commander; on success drop the local key and settings."""
        with self.lock:
            r = self._rt(fid)
            if not r.enrolled:
                keys.drop_commander_key(fid)
                self.settings.forget_commander(fid)
                return None
        try:
            self.client.push(keys.commander_key(fid), fid, 'forget', {})
        except ProtoError as e:
            return str(e)
        keys.drop_commander_key(fid)
        self.settings.forget_commander(fid)
        with self.lock:
            self.rt[fid] = Runtime()
            self.rt[fid].blocked = 'Forgotten. Turn sharing back on to publish again.'
            self.rt[fid].blocked_until = float('inf')
        self._notify()
        return None

    def on_change(self, fn: Callable[[], None]) -> None:
        self.listeners.append(fn)

    def _notify(self) -> None:
        for fn in self.listeners:
            try:
                fn()
            except Exception:
                log.exception('listener failed')

    # ── views for the UI ────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        with self.lock:
            cm = []
            for fid, c in sorted(self.cmdrs.items(), key=lambda kv: kv[1].name):
                r = self._rt(fid)
                cm.append({'fid': fid, 'name': c.name, 'enrolled': r.enrolled, 'verified': r.verified,
                           'leader_of': r.leader_of, 'leader_squadron': r.leader_squadron,
                           'squadron_stale': r.sq_stale,
                           'events': r.events, 'events_note': r.sync_note,
                           'journal': (r.events or {}).get('journal'),
                           'confirmed': r.confirmed, 'confirm_note': r.confirm_note, 'live': r.live,
                           'pub_id': r.pub_id, 'blocked': r.blocked, 'error': r.error, 'last_push': r.last_push,
                           'verify': r.verify_note[0] if r.verify_note and r.verify_note[1] > time.time() else None,
                           'in_game': bool(self.presence_of(fid).get('in_game'))})
            return {'state': self.state, 'status': self.status, 'official': self.client.official,
                    'server': self.client.base, 'commanders': cm, 'update': self.update_available()}

    # ── loop ────────────────────────────────────────────────────────────────
    def _rt(self, fid: str) -> Runtime:
        return self.rt.setdefault(fid, Runtime())

    def run(self) -> None:
        while not self._stop.is_set():
            if not self.publisher.acquire():
                if time.time() - self.standby_at > 30:
                    self.standby_at = time.time()
                    self.status = 'Standing by: another EDCMDR publisher is running on this computer'
                    self._notify()
                self._wake.wait(30)
                self._wake.clear()
                continue
            try:
                self.tick()
            except Exception:
                log.exception('engine tick failed')
            self._wake.wait(TICK)
            self._wake.clear()

    def tick(self) -> None:
        with self.lock:
            state = self.state
            if state != 'stopped':
                self.poll()
        if state != 'running':
            self.status = {'paused': 'Paused', 'stopped': 'Stopped'}[state]
            self._notify()
            return
        now = time.time()
        if now < self.backoff:
            return
        try:
            if now - self.hello_at > HELLO_EVERY or self.server is None:
                self._hello()
            for fid in list(self.cmdrs):
                self._sync(fid, now)
            self.backoff_step = BACKOFF_MIN
            self.force = False
            if self.status not in ('Update required', 'Unofficial build'):
                self.status = 'Connected'
        except ProtoError as e:
            self._fail(e)
        self._notify()

    def _hello(self) -> None:
        j = self.client.hello()
        self.server = j
        self.hello_at = time.time()
        if SPEC['protocol'] not in j.get('protocols', []):
            self.status = 'Update required'
            raise ProtoError('version', 'This client is too old for the server; update it.')
        if not self.client.official:
            self.status = 'Unofficial build'

    def _fail(self, e: ProtoError) -> None:
        if e.code in ('rate', 'maintenance') and isinstance(e.extra.get('retry_after'), int):
            wait = e.extra['retry_after'] + random.randint(5, 60)
        else:
            wait = self.backoff_step
            self.backoff_step = min(BACKOFF_MAX, self.backoff_step * 2)
        self.backoff = time.time() + wait
        if e.code == 'build':
            self.status = 'Unofficial build'
            self.backoff = time.time() + 3600
        elif e.code == 'version':
            self.status = 'Update required'
            self.backoff = time.time() + 3600
        elif e.code == 'maintenance':
            self.status = f'Server maintenance; retrying in {int(wait)} s'
        else:
            self.status = f'Retrying in {int(wait)} s: {e}'
        log.warning('push failed: %s (%s)', e, e.code)

    def _sync(self, fid: str, now: float) -> None:
        c = self.cmdrs[fid]
        r = self._rt(fid)
        if not c.name:
            return
        if r.verifier and now > r.verify_until:
            self._verify_end(r, 'the link expired; press Verify again.')
        elif r.verifier and now >= r.verify_next:
            r.verify_next = now + VERIFY_POLL
            self._verify_step(fid, c, r)
        if r.blocked and now < r.blocked_until:
            return
        prefs = self.settings.prefs(fid)
        if not any(prefs['share'].values()) and not prefs['presence'] and not r.enrolled \
                and not (prefs.get('events', True) and self.auto_verify and self.frontier_token(fid)):
            # Nothing to publish, and no Squad Goals to take part in: nothing to enroll for. (Enrolled for Squad
            # Goals alone, a commander is on no page of the site: the server lists only who has published.)
            r.blocked = None
            return
        key = keys.commander_key(fid)
        try:
            if not r.enrolled:
                j = self.client.push(key, fid, 'enroll', {'name': c.name})
                r.enrolled, r.verified = True, bool(j.get('verified'))
                r.pub_id = j.get('pub_id') or self.settings.commander(fid).get('pub_id')
                self.settings.set_commander(fid, pub_id=r.pub_id, name=c.name)
                r.blocked = None
            pd = digest(prefs)
            if r.prefs_sent != pd:
                r.note(self.client.push(key, fid, 'prefs', prefs))
                if r.prefs_sent is not None:
                    # Changed here or by another host: what is shared may have grown, so send it all again.
                    r.sent.clear()
                    r.next_ok.clear()
                r.prefs_sent = pd
            self._edges(fid, r, now)
            self._snapshot(c, r, key, prefs, now)
            self._presence(c, r, key, prefs, now)
            self._live(fid, r, key, prefs, now)
            self._squadron_refresh(fid, r, key, now)
            self._auto_verify(fid, c, r, now)
            self._squad(fid, r, key, prefs, now)
            self._confirm(fid, r, key, now)
            r.error = None
        except ProtoError as e:
            if e.code in ('claimed', 'not-enrolled'):
                r.blocked = e.args[0]
                r.blocked_until = now + (15 if r.verify_until > now else 3600)
                r.enrolled = False
                return
            if e.code in ('implausible', 'body'):
                r.error = f'{e} ({e.extra.get("field") or e.extra.get("category") or ""})'.strip()
                return
            raise

    def _squadron_refresh(self, fid: str, r: Runtime, key, now: float) -> None:
        """The server says this commander's squadron goes by a name Frontier has not confirmed (renamed, perhaps
        with a new tag): with a Frontier sign-in at hand, confirm it again, no player needed."""
        if not (r.sq_refresh and r.verified) or now < r.sq_refresh_next:
            return
        r.sq_refresh_next = now + REFRESH_EVERY
        token = self.frontier_token(fid)
        if not token:
            r.sq_stale = True
            return
        try:
            j = r.note(self.client.push(key, fid, 'verify-finish', {'access_token': token, 'refresh': True}))
        except ProtoError as e:
            if e.code in ('net', 'reply', 'server', 'maintenance', 'upstream'):
                r.sq_refresh_next = now + 600
            log.info('squadron refresh: %s', e)
            return
        if j.get('refreshed'):
            r.sq_refresh, r.sq_stale = False, False
            r.pub_id = j.get('pub_id') or r.pub_id
            self._notify()

    def _edges(self, fid: str, r: Runtime, now: float) -> None:
        """Login and logout: push what changed at once (after LOGIN_SETTLE at login), confirm later, read live."""
        on = bool(self.presence_of(fid).get('in_game'))
        was, r.in_game = r.in_game, on
        if was is None or was == on:
            return
        if on:
            r.push_at = now + LOGIN_SETTLE
            r.confirm_at = [(now + s, True) for s in CONFIRM_LOGIN]
            r.live_next = now + LOGIN_SETTLE
            r.sync_logout_at = 0.0
        else:
            r.push_at = now
            r.confirm_at = [(now + s, True) for s in CONFIRM_LOGOUT]
            r.live_next = now + LIVE_AFTER_LOGOUT
            r.sync_logout_at = now + SYNC_AFTER_LOGOUT

    def _snapshot(self, c: View, r: Runtime, key, prefs: dict, now: float) -> None:
        edge = bool(r.push_at) and now >= r.push_at
        if edge:
            r.push_at = 0.0
        cats = {}
        got = c.categories()
        since = set(SPEC['statistics_since_login'])
        now_since = {k: v for k, v in (got.get('statistics') or {}).items() if k in since}
        r.marks = {'since': digest(now_since) if now_since else None,
                   'live': digest([(got.get('ranks') or {}).get('rank'),
                                   [k for k in (got.get('carriers') or {}).get('carriers', []) if k.get('type') == 'FleetCarrier']])}
        for cat, data in got.items():
            if cat not in SPEC['snapshot_categories'] or not sharing.shared(prefs, cat):
                continue
            data = sharing.strip(cat, data, prefs)
            d = digest(data)
            if r.sent.get(cat) == d:
                continue
            if not (self.force or edge) and now < r.next_ok.get(cat, 0):
                continue
            cats[cat] = (data, d)
        if not cats:
            return
        j = r.note(self.client.push(key, c.fid, 'snapshot', {'categories': {k: v[0] for k, v in cats.items()}}))
        for cat in j.get('accepted', []):
            if cat in cats:
                r.sent[cat] = cats[cat][1]
                r.next_ok[cat] = now + DEBOUNCE
        for cat in j.get('refused', []):
            if cat in cats:
                r.sent[cat] = cats[cat][1]
        r.last_push = now

    def _presence(self, c: View, r: Runtime, key, prefs: dict, now: float) -> None:
        if not prefs['presence']:
            return
        p = self.presence_of(c.fid)
        d = digest(p)
        last_d, last_t = r.presence_sent
        if d == last_d and (not p['in_game'] or now - last_t < PRESENCE_EVERY) and not self.force:
            return
        r.note(self.client.push(key, c.fid, 'presence', p))
        r.presence_sent = (d, now)
        r.last_push = now
