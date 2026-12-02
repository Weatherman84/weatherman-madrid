"""Prepare append-only, point-in-time challenger records; never run selectors/trades.

This command has no scheduler or deployment hook. Future research recording must
be explicitly started. It cannot backdate predictions from a historical journal.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from weatherman import opportunity_candidate
from weatherman.opportunity_candidate import PROTOCOL, PROTOCOL_SHA256, counterfactual_forecast
from weatherman.opportunity_scanner import canonical_hash, load_airport_config


def record_feed(feed, store, *, now):
    if (feed.get('schema_version') != 'opportunity_scanner_feed_v1'
            or feed.get('contains_outcomes') is not False or feed.get('research_only') is not True
            or feed.get('automatic_execution') is not False or feed.get('automatic_promotion') is not False):
        raise ValueError('Only a causal research-only feed is accepted')
    at = datetime.fromisoformat(feed['generated_at'])
    if not 0 <= (now-at).total_seconds() <= 15*60:
        raise ValueError('Feed is future-dated or too old; historical backdating is forbidden')
    code_sha = hashlib.sha256(Path(opportunity_candidate.__file__).read_bytes()).hexdigest()
    count = 0
    for f in feed['forecasts']:
        zone = ZoneInfo(load_airport_config()['airports'][f['airport']]['timezone'])
        if (f['target_date'] < PROTOCOL['earliest_prospective_validation_target_date']
                or f['target_date'] != now.astimezone(zone).date().isoformat()):
            continue
        generated = datetime.fromisoformat(f['generated_at'])
        observed = datetime.fromisoformat(f['weather_observed_at'])
        scheduled = datetime.fromisoformat(f['checkpoint_scheduled_at'])
        if (not 0 <= (generated-observed).total_seconds() <= 90*60
                or not 0 <= (now-generated).total_seconds() <= 15*60
                or abs((now-scheduled).total_seconds()) > 15*60 or f.get('data_quality_warnings')):
            continue
        prediction = counterfactual_forecast(f)
        if prediction['status'] != 'counterfactual_only':
            continue
        identity = {'airport': f['airport'], 'target_date': f['target_date'], 'checkpoint': f['checkpoint'],
                    'candidate_version': PROTOCOL['candidate_version'], 'protocol_sha256': PROTOCOL_SHA256,
                    'input_sha256': canonical_hash(f)}
        payload = {**identity, 'recorded_at': now.isoformat(), 'input_sha256': canonical_hash(f),
                   'candidate_code_sha256': code_sha, 'input': f,
                   'prediction': {**prediction, 'status': 'prospective_recorded_candidate'},
                   'research_only': True, 'automatic_promotion': False, 'automatic_execution': False}
        payload['record_sha256'] = canonical_hash(payload)
        Path(store).mkdir(parents=True, exist_ok=True)
        path = Path(store)/(canonical_hash(identity)+'.json')
        if path.exists():
            continue  # First valid recording wins, independently of later outcomes.
        with path.open('x') as stream:
            json.dump(payload, stream, allow_nan=False, sort_keys=True)
        count += 1
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--feed', type=Path, required=True)
    parser.add_argument('--store', type=Path, required=True)
    args = parser.parse_args()
    count = record_feed(json.loads(args.feed.read_text()), args.store, now=datetime.now(timezone.utc))
    print(json.dumps({'recorded_predictions': count, 'trades': 0, 'automatic_promotion': False,
                      'automatic_execution': False}))
