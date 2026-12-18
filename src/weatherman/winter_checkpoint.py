"""Additional Madrid winter checkpoint; canonical forecast code stays unchanged."""

from datetime import date, datetime, time, timedelta, timezone
import gzip
import hashlib
import json
from math import isfinite
import os
from pathlib import Path

from .madrid_late_shadow_model import ZONE, digest, distribution, instant, score
from .research_wmp.archive import encode, read_record, seal, write_once

LABEL = "Winter Live @13:00"
SCHEMA = "madrid_winter_checkpoint_v1"
MONTHS = (12, 1, 2)
FLAGS = {"research_only": True, "automatic_promotion": False, "automatic_execution": False}
PUBLIC = "https://raw.githubusercontent.com/Weatherman84/weatherman-madrid/madrid-v11-shadow-data/winter-checkpoint/journal.json"


def cutoff(day):
    return datetime.combine(date.fromisoformat(str(day)), time(13), ZONE).astimezone(timezone.utc)


def due(now):
    now = instant(now)
    day = now.astimezone(ZONE).date()
    return day.month in MONTHS and cutoff(day) - timedelta(minutes=10) <= now < cutoff(day)


def clean_inputs(inputs, as_of):
    """Use actual stored receipts; never replace fetched_at with provider availability."""
    import pandas as pd
    result = dict(inputs)
    at, day = pd.Timestamp(instant(as_of)), inputs["target"]
    for key in ("forecasts", "actuals", "observations", "hourly", "markets", "tafs", "snapshots", "variants"):
        f = inputs[key].copy()
        if f.empty:
            result[key] = f
            continue
        if key in {"actuals", "snapshots", "variants"}:
            f = f[pd.to_datetime(f.target_date).dt.date < day].copy()
        if key == "forecasts":
            # Missing receipt cannot certify a point-in-time input. Older training rows
            # retain their original semantics; today's live sources require a receipt.
            today = pd.to_datetime(f.target_date).dt.date == day
            fetched = pd.to_datetime(f.fetched_at, utc=True, errors="coerce")
            available = pd.to_datetime(f.available_at, utc=True, errors="coerce")
            runs = pd.to_datetime(f.run_at, utc=True, errors="coerce")
            f = f[(~today | fetched.notna()) & (fetched.isna() | (fetched <= at))
                  & (available.isna() | (available <= at)) & (runs <= at)].copy()
        elif key == "observations":
            # The frozen model's release guard remains in force; do not use a report
            # that has not had at least five minutes to be received.
            stamps = pd.to_datetime(f.observed_at, utc=True, errors="coerce")
            f = f[stamps <= at - timedelta(minutes=5)].copy()
        elif key == "hourly":
            f = f[pd.to_datetime(f.run_at, utc=True, errors="coerce") <= at].copy()
        elif key in {"markets", "snapshots", "variants"}:
            f = f[pd.to_datetime(f.captured_at, utc=True, errors="coerce") <= at].copy()
        elif key == "tafs":
            issue = pd.to_datetime(f.issue_time, utc=True, errors="coerce")
            known = pd.to_datetime(f.first_seen_at, utc=True, errors="coerce").fillna(
                pd.to_datetime(f.collected_at, utc=True, errors="coerce"))
            f = f[(issue <= at) & known.notna() & (known <= at)].copy()
        result[key] = f
    result["captured_at"] = instant(as_of)
    return result


def _scored(values, actual):
    p = distribution(values)
    s = score(p, actual)
    s["log_loss_infinite"] = p.get(actual, 0) == 0
    if s["log_loss_infinite"]:
        s["log_loss"] = None
    return s


def validate_record(r):
    if r.get("sha256") != digest({k: v for k, v in r.items() if k != "sha256"}):
        raise ValueError("Winter record digest mismatch")
    return r


def validate_forecast(r):
    validate_record(r)
    p = distribution(r["probabilities"])
    order = sorted((k for k in p if p[k] > 0), key=lambda k: (-round(p[k], 12), k))
    if (r.get("schema") != SCHEMA or r.get("checkpoint") != LABEL or r.get("airport") != "LEMD"
            or any(r.get(k) != v for k, v in FLAGS.items())
            or r.get("evidence_class") != "prospective_winter_checkpoint"
            or instant(r["checkpoint_at"]) != cutoff(r["target_date"])
            or not due(r["input_as_of"])
            or instant(r["input_as_of"]).astimezone(ZONE).date().isoformat() != r["target_date"]
            or not instant(r["input_as_of"]) <= instant(r["generated_at"]) <= instant(r["persisted_at"]) < cutoff(r["target_date"])
            or not 5 * 60 <= (instant(r["input_as_of"]) - instant(r["latest_metar_at"])).total_seconds() <= 45 * 60
            or min(p) < r["observed_max"] or r["modal"] != order[0]
            or r["runner_up"] != (order[1] if len(order) > 1 else None)):
        raise ValueError("Invalid winter pre-cutoff forecast")
    if 'v11_early13' in r:
        from .madrid_v11_early13 import validate_public
        validate_public(r['v11_early13'], r)
    return r


def records(root, kind):
    rows = []
    for path in sorted((Path(root) / kind).glob("*.json")):
        r = read_record(path)
        if kind != "attempts" and path.stem != r["target_date"]:
            raise ValueError("Winter filename/day mismatch")
        rows.append(validate_forecast(r) if kind == "forecasts" else r)
    return rows


def record_forecast(root, inputs, markets, *, run_id, code_revision, clock=None, infer=None, v11_source=None):
    """Compute and fsync a real current-day forecast; no historical date option."""
    from .model_calibration_capture import plain, SOURCE_SHA256
    from .service import build_current_live_nowcast
    from .settings import settings
    from . import service, nowcast as engine
    from .daily_analysis_export import assert_export_safe

    clock = clock or (lambda: datetime.now(timezone.utc))
    now = instant(clock())
    root = Path(root)
    day = now.astimezone(ZONE).date().isoformat()
    if not due(now) or inputs["target"].isoformat() != day:
        return "outside_capture_window"
    if (root / "forecasts" / (day + ".json")).exists():
        return "already_recorded"
    if (root / "gaps" / (day + ".json")).exists():
        return "closed_gap_no_backfill"
    actual_hashes = {"service": hashlib.sha256(Path(service.__file__).read_bytes()).hexdigest(),
                     "nowcast": hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest()}
    if actual_hashes != SOURCE_SHA256:
        raise ValueError("Unsupported canonical engine source")
    inputs = clean_inputs(inputs, now)
    inputs["prior_terminal_status"] = None  # The canonical app uses the same default.
    observations = inputs["observations"]
    local = observations.observed_at.dt.tz_convert(ZONE).dt.date
    today = observations[local == inputs["target"]]
    if today.empty or (now - today.observed_at.max()).total_seconds() > 45 * 60:
        raise ValueError("Missing or stale measured METAR")
    if any(not isfinite(v) or int(v) != v for v in today.temp_c):
        raise ValueError("Integer measured METAR required")
    current = (infer or build_current_live_nowcast)(**inputs)
    if current is None:
        raise ValueError("Fewer than two usable model sources")
    p = {str(k): v for k, v in distribution(current.probabilities).items()}
    ranked = sorted(p, key=lambda k: (-round(p[k], 12), int(k)))
    ranked = [k for k in ranked if p[k] > 0]
    runtime = {k: plain(getattr(settings, k)) for k in (
        "maximum_live_model_age_minutes", "regime_memory_auto_promotion_enabled",
        "regime_memory_allow_promoted", "regime_memory_minimum_oos_days", "regime_memory_oos_start_date")}
    bundle = {"schema": "madrid_canonical_replay_inputs_v1", "inputs": plain(inputs),
              "engine_source_sha256": SOURCE_SHA256, "runtime_settings": runtime}
    assert_export_safe(bundle)
    input_hash = digest(bundle)
    shadow = None
    if v11_source is not None:
        from .madrid_v11_early13 import capture, unavailable, validate_public
        try:
            shadow = capture(inputs, current, v11_source, as_of=now, shared_input_sha256=input_hash)
            validate_public(shadow['public'], {'target_date':day, 'airport':'LEMD', 'checkpoint':LABEL,
                'checkpoint_at':cutoff(day).isoformat(), 'input_as_of':now.isoformat(),
                'input_sha256':input_hash, 'observed_max':int(today.temp_c.max()),
                'latest_metar_at':today.observed_at.max().isoformat()})
            assert_export_safe(shadow)
        except Exception as exc:
            shadow = {'public': unavailable(getattr(exc, 'reason', 'candidate_validation_failed'), type(exc).__name__)}
    generated = instant(clock())
    if generated >= cutoff(day):
        return "late_generation"
    # Both predictions and their replay inputs are durable before persisted_at.
    core = {"input_sha256": input_hash, "bundle": bundle, "probabilities": p,
            "input_as_of": now.isoformat(), "generated_at": generated.isoformat()}
    if shadow is not None:
        core['v11_early13'] = shadow
    object_hash = digest(core)
    body = gzip.compress(encode(core).encode(), mtime=0)
    path = root / "objects" / (object_hash + ".json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    persisted = instant(clock())
    if persisted >= cutoff(day):
        return "late_persistence"
    wrapper_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    r = seal({"schema": SCHEMA, **FLAGS, "airport": "LEMD", "checkpoint": LABEL,
        "target_date": day, "checkpoint_at": cutoff(day).isoformat(),
        "input_as_of": now.isoformat(), "generated_at": generated.isoformat(),
        "persisted_at": persisted.isoformat(), "run_id": run_id, "code_revision": code_revision,
        "code_sha256": wrapper_hash, "engine_source_sha256": SOURCE_SHA256,
        "evidence_class": "prospective_winter_checkpoint", "input_sha256": input_hash,
        "object_sha256": object_hash, "probabilities": p, "modal": int(ranked[0]),
        "runner_up": int(ranked[1]) if len(ranked) > 1 else None,
        "observed_max": int(today.temp_c.max()), "latest_metar_at": today.observed_at.max().isoformat(),
        "center_c": current.final_forecast_mean, "models": plain(current.current),
        "market_snapshot": markets, **({"v11_early13": shadow["public"]} if shadow is not None else {})})
    validate_forecast(r)
    write_once(root / "forecasts" / (day + ".json"), r)
    return "recorded"


def outcome(r, actual, *, evaluated_at):
    validate_forecast(r)
    earliest = datetime.combine(date.fromisoformat(r["target_date"]) + timedelta(days=1), time(6), ZONE)
    if instant(evaluated_at) < earliest or not isfinite(actual) or int(actual) != actual or actual < r["observed_max"]:
        raise ValueError("Invalid or premature Stored-METAR outcome")
    extra = {}
    shadow = r.get('v11_early13', {})
    if shadow.get('status') == 'recorded':
        extra = {'v11_early13': _scored(shadow['candidate'], int(actual)),
                 'v11_early13_reference': _scored(shadow['reference'], int(actual))}
    return seal({"target_date": r["target_date"], "forecast_sha256": r["sha256"],
        "actual": int(actual), "actual_source": "stored-metar-station",
        "evaluated_at": instant(evaluated_at).isoformat(), "scores": {
            "champion_early": _scored(r["probabilities"], int(actual)),
            "persistence": _scored({r["observed_max"]: 1}, int(actual)), **extra}})


def activation(root, now):
    root = Path(root)
    local = instant(now).astimezone(ZONE)
    start = local.date() if local < cutoff(local.date()) else local.date() + timedelta(days=1)
    path = root / "activation.json"
    if not path.exists():
        write_once(path, seal({"activated_at": instant(now).isoformat(), "start_date": start.isoformat()}))
    return validate_activation(read_record(path),now)


def validate_activation(config, now):
    validate_record(config)
    at=instant(config['activated_at'])
    day=at.astimezone(ZONE).date()
    expected=day if at<cutoff(day) else day+timedelta(days=1)
    if config['start_date']!=expected.isoformat() or at>instant(now):
        raise ValueError('Invalid winter activation')
    return config


def coverage(config, forecasts, now):
    now = instant(now)
    local = now.astimezone(ZONE)
    closed = local.date() if now >= cutoff(local.date()) + timedelta(minutes=10) else local.date() - timedelta(days=1)
    start = date.fromisoformat(config["start_date"]) if config else closed + timedelta(days=1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(max(0, (closed-start).days+1))
            if (start + timedelta(days=i)).month in MONTHS]
    known = {r["target_date"] for r in forecasts}
    return {"start_date": config["start_date"] if config else None, "expected_days": len(days),
            "recorded_days": len(set(days) & known), "missing_days": [d for d in days if d not in known]}


def build_journal(root, now):
    root = Path(root)
    config = read_record(root / "activation.json") if (root / "activation.json").exists() else None
    f, o, attempts = records(root, "forecasts"), records(root, "outcomes"), records(root, "attempts")
    by_day = {r["target_date"]: r for r in f}
    for r in f:
        if not config or r["target_date"] < config["start_date"] or instant(r["input_as_of"]) < instant(config["activated_at"]):
            raise ValueError("Forecast predates activation")
        core = json.loads(gzip.decompress((root / "objects" / (r["object_sha256"] + ".json.gz")).read_bytes()))
        if (digest(core) != r["object_sha256"] or digest(core["bundle"]) != r["input_sha256"]
                or core["probabilities"] != r["probabilities"] or core["input_as_of"] != r["input_as_of"]
                or core["generated_at"] != r["generated_at"]):
            raise ValueError("Winter frozen input/object mismatch")
        if 'v11_early13' in r or 'v11_early13' in core:
            from .madrid_v11_early13 import validate_full
            if core.get('v11_early13', {}).get('public') != r.get('v11_early13'):
                raise ValueError('Winter/early13 joint object mismatch')
            validate_full(core['v11_early13'], r)
    for result in o:
        expected = outcome(by_day[result["target_date"]], result["actual"], evaluated_at=result["evaluated_at"])
        if expected != result:
            raise ValueError("Winter outcome score mismatch")
    result = {"schema": SCHEMA, **FLAGS, "checkpoint": LABEL, "airport": "LEMD",
              "generated_at": instant(now).isoformat(), "activation": config,
              "forecasts": f, "outcomes": o, "attempts": attempts,
              "coverage": coverage(config, f, now), "prospective_OOS_days": len(o)}
    return validate_journal(result)


def fetch_journal():
    import httpx
    try:
        with httpx.stream("GET", PUBLIC, timeout=5, follow_redirects=True) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > 12_000_000:
                    raise ValueError("Oversized winter journal")
        return validate_journal(json.loads(body))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {"status": "unavailable", "forecasts": [], "outcomes": []}


def validate_journal(j):
    if j.get("schema") != SCHEMA or j.get("checkpoint") != LABEL or any(j.get(k) != v for k, v in FLAGS.items()):
        raise ValueError("Invalid winter journal identity")
    config=j['activation']
    if config:
        validate_activation(config,j['generated_at'])
    for a in j['attempts']:
        validate_record(a)
        if a['classification']!='operational_attempt_not_forecast' or instant(a['recorded_at'])>instant(j['generated_at']):
            raise ValueError('Invalid winter recording attempt')
    by_day = {}
    for r in j["forecasts"]:
        validate_forecast(r)
        if (not config or r['target_date']<config['start_date']
                or instant(r['input_as_of'])<instant(config['activated_at'])
                or r["target_date"] in by_day or instant(r["persisted_at"]) > instant(j["generated_at"])):
            raise ValueError("Duplicate or future winter forecast")
        by_day[r["target_date"]] = r
    seen = set()
    for r in j["outcomes"]:
        validate_record(r)
        day = r["target_date"]
        if day in seen or instant(r["evaluated_at"]) > instant(j["generated_at"]) or r != outcome(by_day[day], r["actual"], evaluated_at=r["evaluated_at"]):
            raise ValueError("Invalid winter outcome")
        seen.add(day)
    j["coverage"] = coverage(j["activation"], j["forecasts"], j["generated_at"])
    j["prospective_OOS_days"] = len(seen)
    from .madrid_v11_early13 import summary
    j['v11_early13_summary'] = summary(j['forecasts'], j['outcomes'], j['coverage'])
    return j
