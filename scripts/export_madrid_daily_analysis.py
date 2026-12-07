from __future__ import annotations

import argparse
from pathlib import Path

from weatherman.daily_analysis_export import (
    build_daily_analysis_export,
    set_read_only,
    write_export,
)
from weatherman.model_calibration_public import fetch_calibration_journal, scope_journal
from weatherman.model_checkpoint_audit import build_model_checkpoint_audit
from weatherman.db import Session
from weatherman.madrid_late_shadow_public import fetch_journal


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("daily-analysis-latest.json"),
    )
    args = parser.parse_args()

    with Session() as session:
        set_read_only(session)
        payload = build_daily_analysis_export(session, days=args.days)
        session.rollback()
    payload["v11_late_shadow"] = fetch_journal()
    # Network/sidecar work happens after the read-only DB transaction is closed.
    payload["model_calibration_capture"] = scope_journal(fetch_calibration_journal(), payload["checkpoints"])
    payload["model_checkpoint_audit"] = build_model_checkpoint_audit(payload)
    write_export(args.output, payload)
    print(
        {
            "status": "success",
            "output": str(args.output),
            "checkpoints": len(payload["checkpoints"]),
            "actuals": len(payload["actuals"]),
            "contains_credentials": False,
            "production_writes": False,
        }
    )


if __name__ == "__main__":
    main()
