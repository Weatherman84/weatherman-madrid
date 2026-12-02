"""Run one scheduled research operation using the actual clock and durable store."""
import argparse
import json
from pathlib import Path

from weatherman.opportunity_capture_operations import run_collection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', required=True, type=Path)
    args = parser.parse_args()
    result = run_collection(args.store)
    print(json.dumps({k: result[k] for k in ['status', 'recorded_slots', 'missed_slots',
                                          'pending_slots', 'scored_oos_days', 'trades']}))
    if result['last_operation']['status'] == 'collection_error':
        raise SystemExit(2)


if __name__ == '__main__':
    main()
