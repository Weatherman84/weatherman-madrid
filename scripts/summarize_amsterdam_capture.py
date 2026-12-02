"""Offline inventory of sealed pairs. Does not manufacture OOS scores or fills."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from weatherman.opportunity_capture import capture_coverage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(capture_coverage(args.store), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
