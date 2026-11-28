# Maintaining EDCMDR-core and its hosts

## The repositories

| Repo | Visibility | Depends on | Released by |
|---|---|---|---|
| EDCMDR (server) | private | — | `grel`, deploy main |
| EDCMDR-core | public | the server's `protocol/v1/spec.json` (copied, pinned by `protocol.lock`) | `grel` (tag only, no binaries) |
| EDCMDR-client | public | EDCMDR-core, by tag in `requirements.txt` | `grel`, Actions build |
| EDLD | public | EDCMDR-core, by tag in `requirements.txt` (once wired) | `grel`, Actions build |

The server is the source of the protocol. EDCMDR-core is the only copy the hosts use. Hosts never
copy the spec or vendor each other.

## One-time setup on each machine

Use one virtual environment for source runs of every host, with EDCMDR-core installed editable so a
change there is live in the client and EDLD at once:

    python3 -m venv ~/.venvs/ed
    ~/.venvs/ed/bin/pip install -r ~/projects/indevlin/EDCMDR-client/requirements-dev.txt
    ~/.venvs/ed/bin/pip install -e ~/projects/indevlin/EDCMDR-core

Run `pip install -e …/EDCMDR-core` again after any `pip install -r requirements.txt`, which swaps the
editable copy for the pinned tag.

    ~/.venvs/ed/bin/pip show edcmdr-core | grep -i location     editable: points at your checkout

## Workflow A: a change in EDCMDR-core only

Publisher behaviour, keys, settings; no protocol change.

1. EDCMDR-core, on `dev`: change, then `python3 tests/test_core.py`.
2. Run each host's tests against it (editable install): `python3 tests/test_client.py`, EDLD's suite.
3. Add the change to EDCMDR-core's `CHANGELOG.md`, commit on `dev`.
4. `grel` in EDCMDR-core. The tag is what hosts pin.
5. In each host, on `dev`: set the new tag in `requirements.txt`, add a CHANGELOG line if a player
   would notice, commit. Release the host with `grel` when it's ready.

## Workflow B: a protocol change (new kind, category, limit, code)

Order matters: the server must accept it before any client sends it.

1. EDCMDR (server), on `dev`: change `protocol/v1/spec.json` and the code; server tests pass.
2. EDCMDR-core, on `dev`:
   - `python3 scripts/sync_spec.py ../EDCMDR` copies the spec and updates `protocol.lock`
   - if the envelope itself changed: `python3 scripts/make_vectors.py`, and check the diff is what you meant
   - add support, `python3 tests/test_core.py`, CHANGELOG, commit
3. Hosts, on `dev`: use it; tests pass against the editable core.
4. Release in this order: **server** (deploy main) → **EDCMDR-core** (`grel`) → **hosts** (bump the pin,
   `grel`). A host released before the server rejects its new kind with `not-implemented` (501).
5. If old clients must keep working, the server keeps accepting the old form until the hosts' minimum
   build (`hello`'s minimum client) moves past it.

## Workflow C: a host-only change

Journals, UI, integrations. Nothing in EDCMDR-core changes and the pin stays where it is. Normal
`dev` → `grel`.

## Checks before any `grel`

    python3 scripts/sync_spec.py --check        EDCMDR-core: the spec matches the lock
    python3 tests/test_core.py                  EDCMDR-core
    python3 tests/test_client.py                EDCMDR-client
    grep edcmdr-core requirements.txt           each host: the pin is the tag you mean

A host's pin must name a tag that is already pushed to GitHub: Actions install it from there.

## Never

- Copy `spec.json` into a host, or vendor one host into another. (EDLD's `scripts/sync_edcmdr.py` and
  `vendor/edcmdr-client` go away when EDLD moves to EDCMDR-core; don't run the script before then: it
  expects files EDCMDR-client no longer has.)
- Commit a build key. Each host's release workflow writes its own from the `EDCMDR_BUILD_KEY` secret
  and deletes it after the build.
- Put server code or secrets in EDCMDR-core. It is public. What it may hold: the spec, the server's
  *public* keys, and what any client sends anyway.
- Tag anything but main.

## Rotating the server's reply key

1. Server: generate the next key (`bin/keygen.php server`), configure it as *next*.
2. EDCMDR-core: add its public key to `SERVER_KEYS` (current, next), Workflow A, release hosts.
3. Once hosts with both keys are out, switch the server to the new key; later drop the old one from
   `SERVER_KEYS`.
