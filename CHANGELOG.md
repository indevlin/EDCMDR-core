# EDCMDR-core CHANGELOG

Last updated: 20261127

---

## Released in 20261127

### Added
- First release: the protocol spec (pinned by protocol.lock), commander and build keys, signed pushes and signed-reply checks, the shared settings file, the one-publisher lock and the publisher, taken from EDCMDR-client 20261126 without change to what goes over the wire.
- Hosts name themselves (`Client(name, version, build_key)`) and supply commanders by subclassing `Publisher`.
- `tests/vectors.json`: fixed envelopes with their exact bytes and signatures, for every client and the server to test against.
- A PyInstaller hook, found through the `pyinstaller40` entry point, bundles the spec and version with no `--add-data`.
