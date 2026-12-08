"""Export existing public daily JSON to model/checkpoint CSV and JSON; no DB access."""
from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path

from weatherman.model_checkpoint_audit import build_model_checkpoint_audit


def export_files(paths, *, start, end, output):
    documents, manifest = [], []
    for path in paths:
        data = path.read_bytes()
        payload = json.loads(data)
        if not (payload.get("airport") == "LEMD" and payload.get("research_only") is True
                and payload.get("contains_credentials") is False
                and payload.get("writes_production_database") is False
                and payload.get("classification") == "READ-ONLY DAILY ANALYSIS EXPORT"):
            raise ValueError("Input is not a validated read-only Madrid daily export")
        documents.append(payload)
        manifest.append({"file": path.name, "bytes": len(data),
                         "sha256": hashlib.sha256(data).hexdigest(),
                         "generated_at": payload["generated_at"]})
    # Keep whole checkpoint receipts together. Never silently choose between conflicts.
    grouped = {}
    forecasts = []
    for payload in documents:
        forecasts.extend(payload.get("model_forecasts", []))
        for cp in payload.get("checkpoints", []):
            if start <= cp["target_date"] <= end:
                grouped.setdefault((cp["target_date"], cp["checkpoint"]), []).append(cp)
    checkpoints, conflicts = [], []
    for key, candidates in sorted(grouped.items()):
        signatures = {json.dumps(c, sort_keys=True, allow_nan=False) for c in candidates}
        if len(signatures) != 1:
            conflicts.append({"target_date": key[0], "checkpoint": key[1],
                              "reason": "different checkpoint receipts across source exports"})
        else:
            checkpoints.append(candidates[0])
    from weatherman.model_calibration_public import expand_journal
    receipts = {}
    for payload in documents:
        journal = payload.get("model_calibration_capture", {})
        if journal.get("schema"):
            for receipt in expand_journal(journal):
                core = receipt["calculation"]
                if start <= core["target_date"] <= end:
                    receipts.setdefault(receipt["receipt_id"], receipt)
    audit = build_model_checkpoint_audit({"airport": "LEMD", "checkpoints": checkpoints,
                                          "model_forecasts": forecasts}, receipts=list(receipts.values()))
    audit["source_manifest"] = manifest
    audit["window"] = {"start": start, "end": end}
    audit["conflicting_checkpoints"] = conflicts
    labels = ("D-1 Evening @20:00", "D0 Morning @09:00", "First Live @12:00", "Late Live @16:00")
    audit["missing_checkpoints"] = []
    day = date.fromisoformat(start)
    while day <= date.fromisoformat(end):
        for label in labels:
            if (day.isoformat(), label) not in grouped:
                audit["missing_checkpoints"].append({"target_date": day.isoformat(), "checkpoint": label})
        day += timedelta(days=1)
    # Preserve the FULL stored Champion distribution, distinct from any model-stage fit.
    champion_rows = []
    for cp in checkpoints:
        variants = [v for v in cp.get("champion_and_challengers", []) if v.get("variant") == "Champion"]
        champion_rows.append({
            "target_date": cp["target_date"], "checkpoint": cp["checkpoint"],
            "captured_at": cp.get("captured_at"), "recorded_at": cp.get("recorded_at"),
            "checkpoint_status": cp.get("checkpoint_status"),
            "checkpoint_reconstructed": cp.get("checkpoint_reconstructed"),
            "forecast_chain_c": cp.get("forecast_chain_c"),
            "champion": variants[0] if len(variants) == 1 else None,
            "status": "unique_stored_champion" if len(variants) == 1 else "missing_or_ambiguous_champion",
            "actuals": [],
        })
        actuals = {json.dumps(a, sort_keys=True) for p in documents for a in p.get("actuals", [])
                   if a["target_date"] == cp["target_date"] and a.get("is_final_station_actual") is True
                   and a.get("source") == "stored-metar-station"}
        # Multiple physical/AEMET/market sources never replace Stored-METAR.
        champion_rows[-1]["actuals"] = [json.loads(a) for a in sorted(actuals)]
    output.mkdir(parents=True, exist_ok=True)
    (output / "model-checkpoint-audit.json").write_text(json.dumps(audit, indent=2, allow_nan=False) + "\n")
    (output / "stored-champion-checkpoints.json").write_text(json.dumps(champion_rows, indent=2, allow_nan=False) + "\n")
    if audit["rows"]:
        with (output / "model-checkpoint-audit.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(audit["rows"][0]))
            writer.writeheader()
            writer.writerows(audit["rows"])
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end must not precede --start")
    result = export_files(args.inputs, start=args.start.isoformat(), end=args.end.isoformat(), output=args.output)
    print(json.dumps({"coverage": result["coverage"], "missing_checkpoints": len(result["missing_checkpoints"]),
                      "conflicting_checkpoints": len(result["conflicting_checkpoints"])}))


if __name__ == "__main__":
    main()
