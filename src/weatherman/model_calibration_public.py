"""Separate append-only calibration journal; bounded public reads, no DB access."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import httpx

from .model_calibration_capture import digest, encoded, validate_receipt

PUBLIC_URL = 'https://raw.githubusercontent.com/Weatherman84/weatherman-madrid/madrid-model-calibration-data/journal.json'
JOURNAL_SCHEMA = 'madrid_model_calibration_journal_v1'
MAX_RECEIPTS = 128  # 31 daily-export days plus tomorrow's D-1, all four checkpoints
MAX_BYTES = 25_000_000


def expand_journal(journal):
    if (journal.get('schema') != JOURNAL_SCHEMA or journal.get('airport') != 'LEMD'
            or journal.get('research_only') is not True
            or journal.get('automatic_promotion') is not False
            or journal.get('automatic_execution') is not False
            or len(journal.get('receipts', [])) > MAX_RECEIPTS):
        raise ValueError('Unsupported calibration journal')
    receipts, seen = [], set()
    for item in journal['receipts']:
        receipt = deepcopy(item)
        for row in receipt['calculation']['model_rows']:
            row['training_sample'] = journal['training_samples'][row['training_sample_sha256']]
        validate_receipt(receipt)
        if receipt['receipt_id'] in seen:
            raise ValueError('Duplicate calibration receipt')
        seen.add(receipt['receipt_id'])
        receipts.append(receipt)
    return receipts


def append_capture(store: Path, capture):
    if (capture.get('schema') != 'madrid_model_calibration_capture_v1'
            or capture.get('airport') != 'LEMD'
            or capture.get('writes_production_database') is not False
            or capture.get('contains_credentials') is not False):
        raise ValueError('Invalid collector calibration artifact')
    # Validate everything before changing any existing output.
    receipts = [validate_receipt(r) for r in capture['committed_receipts']]
    folder = store / 'receipts'
    folder.mkdir(parents=True, exist_ok=True)
    added = 0
    for receipt in receipts:
        path = folder / (receipt['receipt_id'] + '.json')
        if path.exists():
            previous = validate_receipt(json.loads(path.read_text()))
            if previous['calculation'] != receipt['calculation']:
                raise ValueError('Refusing to overwrite an existing calibration receipt')
            continue
        # First commit observation remains immutable on repeated collector attempts.
        with path.open('xb') as handle:
            handle.write(encoded(receipt) + b'\n')
        added += 1
    if not added and (store / 'journal.json').exists():
        previous_journal = json.loads((store / 'journal.json').read_text())
        if previous_journal.get('all_time_receipts') == len(list(folder.glob('*.json'))):
            expand_journal(previous_journal)
            return {'added': 0, 'journal_changed': False}
    all_receipts = [validate_receipt(json.loads(p.read_text())) for p in folder.glob('*.json')]
    recent = sorted(all_receipts, key=lambda r: (r['calculation']['captured_at'], r['receipt_id']))[-MAX_RECEIPTS:]
    samples, stripped = {}, []
    for original in recent:
        item = deepcopy(original)
        for row in item['calculation']['model_rows']:
            sample = row.pop('training_sample')
            key = row['training_sample_sha256']
            if key in samples and samples[key] != sample:
                raise ValueError('Conflicting training sample')
            samples[key] = sample
        stripped.append(item)
    journal = {'schema': JOURNAL_SCHEMA, 'airport': 'LEMD', 'research_only': True,
               'automatic_promotion': False, 'automatic_execution': False,
               'generated_at': datetime.now(timezone.utc).isoformat(),
               'all_time_receipts': len(all_receipts), 'receipts': stripped, 'training_samples': samples}
    expand_journal(journal)
    if len(encoded(journal)) > MAX_BYTES:
        raise ValueError('Calibration journal exceeds public-reader bound')
    from .daily_analysis_export import assert_export_safe
    assert_export_safe(journal)
    (store / 'journal.json').write_bytes(encoded(journal) + b'\n')
    return {'added': added, 'journal_changed': True, 'recent_receipts': len(recent),
            'journal_sha256': digest(journal)}


def fetch_calibration_journal():
    try:
        with httpx.stream('GET', PUBLIC_URL, follow_redirects=True, timeout=8) as response:
            response.raise_for_status()
            chunks, length = [], 0
            for chunk in response.iter_bytes():
                length += len(chunk)
                if length > MAX_BYTES:
                    raise ValueError('Calibration journal too large')
                chunks.append(chunk)
        journal = json.loads(b''.join(chunks))
        expand_journal(journal)
        return journal
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {'status': 'calibration_journal_unavailable', 'receipts': [], 'training_samples': {}}


def scope_journal(journal, checkpoints):
    if journal.get('schema') != JOURNAL_SCHEMA:
        return journal
    keys = {(c['target_date'], c['checkpoint']) for c in checkpoints}
    result = {key: value for key, value in journal.items() if key not in ('receipts', 'training_samples')}
    result['receipts'] = [r for r in journal['receipts']
                          if (r['calculation']['target_date'], r['calculation']['checkpoint']) in keys]
    needed = {row['training_sample_sha256'] for r in result['receipts'] for row in r['calculation']['model_rows']}
    result['training_samples'] = {key: journal['training_samples'][key] for key in needed}
    expand_journal(result)
    return result
