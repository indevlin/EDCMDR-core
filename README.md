# EDCMDR-core

The part of publishing to [ED Commanders](https://edcmdr.com) that every host shares:

- `spec` — the protocol spec, bundled as package data and pinned by `protocol.lock`
- `keys` — commander keys (one per FID), the build key, the server keys replies are signed with
- `proto` — signed pushes to `/api/v1/ingest`, `hello`, signed-reply checks, Frontier token exchange
- `settings` — `settings.json` in the EDCMDR config directory: sharing switches and delays per commander,
  re-read when another host changes it; `to_flat()` / `from_flat()` for a host's own config
- `state` — journal events → categories; the host feeds it events, it reads no files
- `frontier` — when to remind a player about their Frontier sign-in
- `single` — one publisher per computer
- `publisher` — enroll, prefs, verification, debounced snapshots, presence, squadron refresh, backoff

A host reads the game its own way and hands the publisher what it found. EDCMDR-client and EDLD both
publish through it, as the same installation: same keys, same settings, one at a time.

## Using it from a host

```python
from edcmdr_core import keys
from edcmdr_core.proto import Client
from edcmdr_core.publisher import Publisher
from edcmdr_core.settings import Settings


class MyHost(Publisher):
    def poll(self):               # read journals, or nothing if the host reads them elsewhere
        ...

    def commanders(self):         # {fid: view}; a view has fid, name and categories()
        ...

    def presence_of(self, fid):   # {'in_game': bool, ...}
        ...


client = Client('EDLD', '20261127', keys.load_build_key(EMBEDDED_OR_NONE))
host = MyHost(Settings(), client)
host.start()
```

Optional hooks: `frontier_token(fid)` (a kept Frontier sign-in, for squadron refresh and Squad Goals),
`on_verified()`, `on_state()`, `on_shutdown()`, `update_available()`.

One sign-in: when `frontier_token(fid)` gives a token, an enrolled commander who is not verified yet is
verified with it automatically (`auto_verify`), and `verify_with_token(fid)` does the same on request.
The browser verification (`verify_start`) is only for hosts without a Frontier sign-in of their own.

Squad Goals (beta, still being tested; its calls may change while it is) run by themselves for a verified commander whose `events` pref is on (the default): the
engine reads their events every 15 minutes and, while one is open, has the server read Frontier's
journal with `frontier_token(fid)`. A UI reads `events_of(fid)` (also in `snapshot()` as `events`,
with `events_note` when the player must sign in to Frontier), and calls `refresh_events()`,
`event_admin(fid, action, **body)`, `event_join(fid, code)` and `sync_events_now(fid)`.

Pushes are refused by the server unless signed with a build key it lists. Release builds embed theirs
and pass it to `load_build_key()`; source runs read `$EDCMDR_BUILD_KEY` or `~/.config/edcmdr/build.key`.

## Installing

Pinned by tag in the host's `requirements.txt`:

    edcmdr-core @ git+https://github.com/indevlin/EDCMDR-core@20261127

Working on both at once (compat mode, so PyInstaller builds of the host still find it):

    pip install -e ../EDCMDR-core --config-settings editable_mode=compat

PyInstaller picks up the bundled hook through the `pyinstaller40` entry point, so the spec travels
with any frozen host.

## Protocol spec

The server repository is the source of the spec.

    python3 scripts/sync_spec.py ../EDCMDR     copy it and update protocol.lock
    python3 scripts/sync_spec.py --check       the bundled spec matches the lock

`tests/vectors.json` holds fixed envelopes with their exact bytes and signatures
(`scripts/make_vectors.py` writes it). Any client, and the server's tests, can check against it.

## Tests

```sh
python3 tests/test_core.py
```

CI runs them as `python -X warn_default_encoding -W error::EncodingWarning -m unittest --durations 10
tests/test_core.py`, so a file opened without `encoding='utf-8'` fails on Linux too, not only on Windows.

## Licence

MIT. See [LICENSE](LICENSE).
