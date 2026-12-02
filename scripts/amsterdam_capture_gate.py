"""Cheap stdlib-only clock gate; no weather/market API and no backdating CLI."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo


def due(store, now):
    activation = json.loads((Path(store)/'activation.json').read_text())
    if not activation.get('enabled'):
        return False
    today = now.astimezone(ZoneInfo('Europe/Amsterdam')).date().isoformat()
    if today < activation['first_target_date']:
        return False
    path = Path(store)/'plans'/(today+'.json')
    if not path.exists():
        return True
    plan = json.loads(path.read_text())
    for slot in plan['slots']:
        if abs((now-datetime.fromisoformat(slot['checkpoint_utc'])).total_seconds()) <= 900:
            recorded = False
            for prediction in (Path(store)/'predictions').glob('*.json'):
                row = json.loads(prediction.read_text())
                if row.get('target_date') == today and row.get('baseline', {}).get('checkpoint') == slot['checkpoint']:
                    digest = row.pop('record_sha256', None)
                    expected = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                    if digest != expected or row.get('status') != 'paired_weather_prediction' or row.get('quality_reasons'):
                        raise ValueError('Invalid existing prediction; refusing to hide a lost slot')
                    recorded = True
                    break
            if not recorded:
                return True
    journal_path = Path(store)/'journal.json'
    if journal_path.exists() and now.hour >= 18:
        journal = json.loads(journal_path.read_text())
        return datetime.fromisoformat(journal['generated_at']) < datetime.fromisoformat(plan['slots'][-1]['checkpoint_utc'])+timedelta(minutes=15)
    return False


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', required=True, type=Path)
    args = parser.parse_args()
    should_run = os.environ.get('GITHUB_EVENT_NAME') in {'push', 'workflow_dispatch'} or due(args.store, datetime.now(timezone.utc))
    print('due='+('true' if should_run else 'false'))
