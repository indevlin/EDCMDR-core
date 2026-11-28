#!/usr/bin/env python3
"""Copy the protocol spec from an EDCMDR server checkout and update protocol.lock.

  python3 scripts/sync_spec.py [PATH_TO_EDCMDR]      default ../EDCMDR
  python3 scripts/sync_spec.py --check               the bundled spec matches protocol.lock
"""
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / 'protocol.lock'


def main() -> int:
    lock = json.loads(LOCK.read_text(encoding='utf-8'))
    dest = ROOT / lock['path']
    if sys.argv[1:] == ['--check']:
        have = hashlib.sha256(dest.read_bytes()).hexdigest()
        if have != lock['sha256']:
            sys.exit(f'{lock["path"]} ({have}) does not match protocol.lock ({lock["sha256"]})')
        print(f'{lock["path"]} matches protocol.lock')
        return 0
    server = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT.parent / 'EDCMDR').expanduser().resolve()
    src = server / lock['server_path']
    json.loads(src.read_bytes())
    shutil.copy2(src, dest)
    lock['sha256'] = hashlib.sha256(dest.read_bytes()).hexdigest()
    LOCK.write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8')
    print(f'{src} -> {lock["path"]} ({lock["sha256"]})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
