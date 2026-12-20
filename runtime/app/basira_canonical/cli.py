"""Command line: export S0 to canonical JSONL, or rebuild/compare (see roundtrip.py)."""
import argparse
import json
import sys

from .adapters.snapshot_s0 import SnapshotS0Adapter
from .builtin_types import default_registry
from .export import run_export
from .identity import IdentityMap

S0_EXPECTED = {'documents': 71837, 'quran_text': 6236, 'hadith_text': 46891, 'fatwa': 18710, 'provenance': 72793}
LIMITATIONS = (
    'Hashes prove internal consistency with S0, not fidelity to upstream sources.',
    'Hadith grades are imported as stated; normalized grade categories (grade) are not assigned; upstream_category comes from the intermediary dataset.',
    'Quran surah_name, fatwa scholar and publication_date are not present in S0 and are null.',
    'Records whose natural source key is shared received UUID identities pending an owner decision.',
    'Upstream repository commits and acquisition dates are unknown.',
)


def main(argv=None):
    p = argparse.ArgumentParser(prog='basira_canonical')
    sub = p.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('export-s0')
    e.add_argument('--snapshot', required=True)
    e.add_argument('--expected-sha256', required=True)
    e.add_argument('--snapshot-id', default='basira-S0-20261019-f25d3787')
    e.add_argument('--out', required=True)
    e.add_argument('--identity-map', help='existing identity_map.jsonl to reuse')
    a = p.parse_args(argv)
    adapter = SnapshotS0Adapter(a.snapshot, a.expected_sha256, a.snapshot_id)
    imap = IdentityMap.load(a.identity_map) if a.identity_map else None
    result = run_export(adapter, default_registry(), a.out, imap, S0_EXPECTED, LIMITATIONS)
    print(json.dumps({k: v for k, v in result.items() if k != 'entries'}, ensure_ascii=False, indent=1))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
