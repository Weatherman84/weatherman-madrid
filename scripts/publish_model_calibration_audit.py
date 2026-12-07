"""Append committed collector receipts to a separate data checkout; never query DB."""
import argparse
import json
from pathlib import Path

from weatherman.model_calibration_public import append_capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--store', type=Path, required=True)
    parser.add_argument('--expected-run-id', required=True)
    parser.add_argument('--expected-source-commit', required=True)
    args = parser.parse_args()
    capture = json.loads(args.input.read_text())
    if any(str(r.get('source_run_id')) != args.expected_run_id
           or r.get('source_commit') != args.expected_source_commit
           for r in capture['committed_receipts']):
        raise ValueError('Artifact provenance does not match the requested collector run')
    print(json.dumps(append_capture(args.store, capture)))


if __name__ == '__main__':
    main()
