"""One manual current-day EHAM capture; no scheduler, trades or database access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from weatherman.opportunity_capture import capture_once


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', required=True, type=Path)
    parser.add_argument('--peak-feed', type=Path, help='Optional existing outcome-free feed for prior-day peak history')
    args = parser.parse_args()
    existing = json.loads(args.peak_feed.read_text()) if args.peak_feed else None
    print(json.dumps(capture_once(args.store, existing_feed=existing), sort_keys=True))


if __name__ == '__main__':
    main()
