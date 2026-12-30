"""The protocol spec the server publishes, bundled as package data."""
import hashlib
import json
from importlib import resources

_FILE = resources.files(__package__).joinpath('protocol', 'v1', 'spec.json')
RAW: bytes = _FILE.read_bytes()
SHA256: str = hashlib.sha256(RAW).hexdigest()
SPEC: dict = json.loads(RAW)

#: The sharing switches, in the order hosts list them (alphabetical by name, presence last).
SHAREABLE: list[str] = list(SPEC['shares'])
DELAYS: list[int] = SPEC['delays']
DELAY_LABELS = {0: 'None', 3600: '1 hour', 43200: '12 hours', 86400: '1 day', 604800: '1 week'}
