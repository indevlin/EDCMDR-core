#!/usr/bin/env python3
"""Write tests/vectors.json: fixed envelopes, their exact bytes and signatures. Rerun only when the envelope changes."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from edcmdr_core import keys, proto  # noqa: E402

SEED = bytes(range(32))
BUILD_SEED = bytes(range(32, 64))
CASES = [
    {'kind': 'enroll', 'fid': 'F1234567', 'body': {'name': 'MERRICK CALBRUIN'}},
    {'kind': 'prefs', 'fid': 'F1234567', 'body': {'share': {'ranks': True}, 'delay': {'ranks': 3600}}},
    {'kind': 'snapshot', 'fid': 'F1234567', 'body': {'categories': {'ranks': {'ranks': {'Combat': 7}}}}},
    {'kind': 'squadron', 'fid': 'F1234567', 'body': {'squadron_id': 110393, 'tagline': 'Ôre & “quotes”'}},
]


def main() -> int:
    k = Ed25519PrivateKey.from_private_bytes(SEED)
    b = Ed25519PrivateKey.from_private_bytes(BUILD_SEED)
    out = {'seed': keys.b64u(SEED), 'build_seed': keys.b64u(BUILD_SEED),
           'key': keys.b64u(keys.raw_pub(k)), 'build_id': keys.key_id(keys.raw_pub(b)), 'cases': []}
    for i, c in enumerate(CASES):
        ts, seq = 1795593600 + i, 1795593600000 + i
        raw = proto.envelope(k, c['fid'], c['kind'], c['body'], ts, seq, 'EDCMDR-vectors', '20261127', 'linux')
        out['cases'].append({**c, 'ts': ts, 'seq': seq, 'raw': raw.decode(), 're': proto.reply_ref(raw),
                             'sig': keys.b64u(k.sign(raw)), 'build_sig': keys.b64u(b.sign(raw))})
    (ROOT / 'tests' / 'vectors.json').write_text(json.dumps(out, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'{len(CASES)} vectors')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
