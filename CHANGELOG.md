# EDCMDR-core CHANGELOG

Last updated: 20261128

---

## Released in 20261128

### Added
- `edcmdr_core.state`: journal events → the categories ED Commanders accepts, with the ship-name table. It reads no files: each host feeds it events in journal order from its own reader. Feeding an event twice leaves the state as it was.
- `settings.to_flat()` / `from_flat()` and `LABELS`: sharing as flat keys for a host's own config, with the rules every host applies (presence is a section and a flag, net worth needs statistics, portraits are never delayed).
- `edcmdr_core.frontier`: when to remind a player about their Frontier sign-in (5 days before its 30, and once it has ended).

### Changed
- `Settings` re-reads `settings.json` when another host changed it: reads look at most once a second, writes always merge first.

## Released in 20261127

### Added
- First release: the protocol spec (pinned by protocol.lock), commander and build keys, signed pushes and signed-reply checks, the shared settings file, the one-publisher lock and the publisher, taken from EDCMDR-client 20261126 without change to what goes over the wire.
- Hosts name themselves (`Client(name, version, build_key)`) and supply commanders by subclassing `Publisher`.
- `tests/vectors.json`: fixed envelopes with their exact bytes and signatures, for every client and the server to test against.
- A PyInstaller hook, found through the `pyinstaller40` entry point, bundles the spec and version with no `--add-data`.
