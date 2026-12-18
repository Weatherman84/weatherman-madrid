from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from runtime_bootstrap import discard_stale_weatherman_modules

discard_stale_weatherman_modules("1.0.27")

import pandas as pd
import streamlit as st

from weatherman.aemet_live import (
    archive_path as aemet_archive_path,
    curve_rows as aemet_curve_rows,
    filter_metar_day,
    observation_freshness,
    fetch_public_aemet_json,
    normalized_public_base_url,
)
from weatherman.aemet_metar_shadow import build_shadow_diagnostics
from weatherman.analytics import (
    detect_market_model_conflict,
)
from weatherman.catalog import trading_airports
from weatherman.cockpit_data import (
    champion_variant_lookup, checkpoint_reliability, combine_cockpit_data,
    invalidate_cockpit_cache, temperature_bucket,
    load_cockpit_details, load_madrid_data, load_madrid_history, transfer_diagnostics,
)
from weatherman.db import init_db
from weatherman.decision import build_trade_decision
from weatherman.probability_calibration import build_probability_calibration
from weatherman.probability_safety import assess_trade_probability
from weatherman.service import (
    build_current_live_nowcast,
    collect_live_trading_refresh,
    collect_research_checkpoints,
)
from weatherman.settings import settings
from weatherman.research_ui import render_research_tracks
from weatherman.forward_shadow_public import fetch_forward_shadow_journal
from weatherman.promotion_gate_transparency import build_analog_promotion_report
from weatherman.madrid_late_shadow_display import (
    table_view_for_target, checkpoint_shadow_value, bucket_shadow_value, component_views,
    stored_late_champion,
)
from weatherman.madrid_late_shadow_public import fetch_journal as fetch_v11_shadow_journal
from weatherman.madrid_live_trace import retained_view, render_champion_trace
from weatherman.winter_checkpoint import fetch_journal as fetch_winter_journal, MONTHS as WINTER_MONTHS
from weatherman.winter_checkpoint_ui import append_early13_columns, early13_components, append_checkpoint as append_winter_checkpoint, view_for_target as winter_view_for_target, render as render_winter_checkpoint
from weatherman.terminology import EVIDENCE_GLOSSARY, FRESHNESS_GLOSSARY


st.set_page_config(
    page_title="Weatherman Madrid",
    page_icon="🌡️",
    layout="wide",
)
st.markdown("""<style>
[data-testid="stMetricValue"] {white-space: normal; overflow-wrap: anywhere;}
[data-testid="stMetricValue"] > div {white-space: normal; overflow: visible;
text-overflow: clip; font-size: clamp(1.1rem, 2.1vw, 2rem);}
</style>""", unsafe_allow_html=True)


def local_time(value: object, zone: str, *, seconds: bool = False) -> str:
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(parsed):
        return "—"
    pattern = "%d.%m.%Y %H:%M:%S LT" if seconds else "%d.%m.%Y %H:%M LT"
    return pd.Timestamp(parsed).tz_convert(zone).strftime(pattern)


def temperature(value: object, *, digits: int = 1) -> str:
    number = pd.to_numeric(value, errors="coerce")
    return f"{float(number):.{digits}f} °C" if pd.notna(number) else "—"


def percentage(value: object, *, digits: int = 0) -> str:
    number = pd.to_numeric(value, errors="coerce")
    return f"{float(number):.{digits}%}" if pd.notna(number) else "—"


def render_analog_promotion_gate(report: dict[str, object]) -> None:
    """Render advisory gate evidence without changing the protected engine."""
    gates = dict(report.get("gates") or {})
    labels = {
        "combined_live": "Combined live (unchanged)",
        "first_live_12_00": "First Live 12:00",
        "late_live_16_00": "Late Live 16:00",
    }
    rows = []
    for key, label in labels.items():
        gate = dict(gates.get(key) or {})
        metrics = dict(gate.get("metrics") or {})
        blockers = list(gate.get("blockers") or [])
        rows.append({
            "Gate": label,
            "Status": gate.get("status", "—"),
            "OOS days": gate.get("oos_days", 0),
            "MAE gain": metrics.get("mae_gain_c"),
            "Brier gain": metrics.get("brier_gain"),
            "Champion modal hits": metrics.get("champion_modal_bucket_hits", 0),
            "Analog modal hits": metrics.get("analog_modal_bucket_hits", 0),
            "Blocker": ", ".join(blockers) if blockers else "none",
            "Recommendation": gate.get("recommendation", "CONTINUE_SHADOW"),
        })
    with st.expander("Analog Memory promotion gate · transparent research view"):
        st.caption(
            "Diagnostic only: research_only=true, automatic_promotion=false. The "
            "Champion, thresholds and betting logic are unchanged. Modal-bucket hits "
            "and rounded-center hits are counted separately."
        )
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        scope = st.selectbox(
            "Gate details", options=list(labels), format_func=labels.get,
            key="analog-promotion-gate-scope",
        )
        selected = dict(gates.get(scope) or {})
        provenance = selected.get("provenance_review") or {}
        if provenance:
            st.caption("Provenance review pending: " + str(provenance.get("recording_counts", {}))
                       + ". Provider availability is not proof of received inputs. No release authorized.")
        conditions = pd.DataFrame(selected.get("conditions") or [])
        if conditions.empty:
            st.info("No settled paired evidence is available for this gate.")
        else:
            st.dataframe(
                conditions[[
                    "condition", "actual", "operator", "threshold", "status", "basis",
                ]].rename(columns={
                    "condition": "Condition", "actual": "Actual",
                    "operator": "Operator", "threshold": "Configured threshold",
                    "status": "Result", "basis": "Definition",
                }),
                hide_index=True, width="stretch",
            )
        used_days = pd.DataFrame(selected.get("used_days") or [])
        if not used_days.empty:
            st.caption(
                f"Reproducible evidence: {len(used_days)} selected airport-days; "
                f"evaluation version {report.get('evaluation_version', '—')}."
            )
            st.dataframe(used_days, hide_index=True, width="stretch")


def latest_market_frame(markets: pd.DataFrame) -> pd.DataFrame:
    if markets.empty:
        return markets
    result = markets.copy()
    result["captured_at"] = pd.to_datetime(result.captured_at, utc=True, errors="coerce")
    return result.sort_values("captured_at").drop_duplicates("market_id", keep="last")


def checkpoint_rows(
    snapshots: pd.DataFrame,
    variants: pd.DataFrame,
    *,
    target,
    zone: str,
    labels: list[str],
) -> pd.DataFrame:
    if snapshots.empty:
        selected = pd.DataFrame()
    else:
        selected = snapshots.copy()
        selected["target_date"] = pd.to_datetime(
            selected.target_date, errors="coerce"
        ).dt.date
        selected["captured_at"] = pd.to_datetime(
            selected.captured_at, utc=True, errors="coerce"
        )
        selected = selected[
            selected.target_date.eq(target) & selected.checkpoint_label.isin(labels)
        ].sort_values("captured_at").drop_duplicates("checkpoint_label", keep="last")
    by_label = {
        str(row.checkpoint_label): row for row in selected.itertuples()
    } if not selected.empty else {}
    distributions = champion_variant_lookup(variants)
    rows = []
    for label in labels:
        row = by_label.get(label)
        recorded_at = getattr(row, "checkpoint_recorded_at", None) if row else None
        if recorded_at is None or bool(pd.isna(recorded_at)):
            recorded_at = getattr(row, "captured_at", None) if row else None
        reconstructed = bool(
            row and getattr(row, "checkpoint_reconstructed", False)
        )
        hours_to_peak = pd.to_numeric(
            getattr(row, "hours_to_peak", None) if row else None,
            errors="coerce",
        )
        late_post_peak = bool(
            row
            and label.startswith(("First Live", "Late Live"))
            and pd.notna(hours_to_peak)
            and float(hours_to_peak) < 0
        )
        summary = (
            distributions.get(
                (
                    str(getattr(row, "airport", "")),
                    getattr(row, "target_date", None),
                    pd.Timestamp(getattr(row, "captured_at")),
                )
            )
            if row
            else None
        ) or {}
        modal_bucket = summary.get("modal_bucket")
        modal_probability = summary.get("modal_probability")
        runner_up_bucket = summary.get("runner_up_bucket")
        runner_up_probability = summary.get("runner_up_probability")
        center = getattr(row, "final_forecast_c", None) if row else None
        rows.append(
            {
                "Checkpoint": label,
                "Modal bucket": (
                    f"{modal_bucket} °C" if modal_bucket is not None else "—"
                ),
                "Top-1 probability": percentage(modal_probability, digits=1),
                "Runner-up": (
                    f"{runner_up_bucket} °C · {percentage(runner_up_probability, digits=1)}"
                    if runner_up_bucket is not None
                    else "—"
                ),
                "Top-1 gap": (
                    f"{float(summary['top_gap_pp']):.1f} PP"
                    if summary.get("top_gap_pp") is not None
                    else "—"
                ),
                "Champion center": temperature(center, digits=2),
                "Center bucket": (
                    f"{temperature_bucket(center)} °C"
                    if temperature_bucket(center) is not None
                    else "—"
                ),
                "Recorded": local_time(
                    recorded_at,
                    zone,
                ),
                "METAR used": local_time(
                    getattr(row, "latest_metar_at", None) if row else None,
                    zone,
                ),
                "Evidence": (
                    "reconstructed"
                    if reconstructed
                    else "late/post-peak"
                    if late_post_peak
                    else "scheduled"
                    if row and "scheduled" in str(getattr(row, "checkpoint_status", ""))
                    else "missing"
                ),
                "Freshness": (
                    str(getattr(row, "freshness_status", None) or "unavailable")
                    if row
                    else "unavailable"
                ),
            }
        )
    return pd.DataFrame(rows)


@st.cache_data(ttl=60, show_spinner=False)
def load_v11_shadow_journal() -> dict:
    return fetch_v11_shadow_journal()


@st.cache_data(ttl=60, show_spinner=False)
def load_winter_checkpoint_journal() -> dict:
    return fetch_winter_journal()


@st.cache_data(ttl=60, show_spinner=False)
def load_aemet_live(base_url: str) -> dict:
    return fetch_public_aemet_json(base_url, "aemet-live.json")


@st.cache_data(ttl=300, max_entries=24, show_spinner=False)
def load_aemet_curve(base_url: str, path: str, version: str) -> dict:
    del version  # The observation timestamp is deliberately part of the cache key.
    return fetch_public_aemet_json(base_url, path)


@st.fragment(run_every=timedelta(minutes=5))
def render_aemet_station_panel(
    target_date,
    metar_records: list[dict],
    timezone_name: str,
) -> None:
    metar_records = filter_metar_day(metar_records, target_date, timezone_name)
    st.subheader("AEMET 3129 · Physical station observations")
    base_url = normalized_public_base_url(settings.aemet_public_base_url)
    if base_url is None:
        st.info(
            "AEMET live data is not configured yet. Add the credential-free Worker "
            "origin as AEMET_PUBLIC_BASE_URL in Streamlit Secrets."
        )
        return

    today_local = datetime.now(ZoneInfo(timezone_name)).date()
    live: dict = {}
    try:
        if target_date == today_local:
            live = load_aemet_live(base_url)
            version = str(
                live.get("last_successful_fetch_at")
                or (live.get("latest_observation") or {}).get("observed_at")
                or "initial"
            )
            day = load_aemet_curve(base_url, "aemet-today.json", version)
        else:
            path = aemet_archive_path(target_date)
            day = load_aemet_curve(base_url, path, target_date.isoformat())
    except Exception as exc:
        st.warning(f"AEMET data unavailable: {type(exc).__name__}: {exc}")
        return

    if day.get("local_date") != target_date.isoformat():
        st.warning("AEMET has no matching daily series yet. Waiting for this Madrid date.")
        return
    latest = day.get("latest_observation") or {}
    physical_max = day.get("physical_tmax") or {}
    diagnostics = build_shadow_diagnostics(day, metar_records)
    ground_truth = diagnostics["ground_truth"]
    provider_status = str(live.get("provider_status") or "archived")
    freshness, age = observation_freshness(latest.get("observed_at"))
    if target_date != today_local:
        freshness, age = "archived", None
    age_label = f"{age:.0f} min · {freshness}" if age is not None else "archived"

    def compact_time(value):
        parsed = pd.to_datetime(value, utc=True, errors="coerce")
        return (pd.Timestamp(parsed).tz_convert(timezone_name).strftime("%d.%m. · %H:%M LT")
                if pd.notna(parsed) else "—")

    # fint is a report timestamp; its use as an exact maximum time is unverified.
    peak_at = physical_max.get("peak_at") if physical_max.get("peak_time_verified") else None
    max_time = peak_at or physical_max.get("report_at") or physical_max.get("observed_at")
    max_time_label = "Tmax time" if peak_at else "Tmax report time"
    a1, a2, a3 = st.columns(3)
    a1.metric("AEMET now", temperature(latest.get("temperature_c")),
              help="Decimal physical station observation; hourly public series.")
    a2.metric("Physical Tmax", temperature(physical_max.get("value_c")),
              help="Highest available tamax, falling back to ta; not a Market Actual.")
    a3.metric(max_time_label, compact_time(max_time),
              help="Full timestamp: " + local_time(max_time, timezone_name)
              + ". A report time does not establish an exact physical peak time.")
    a4, a5, a6 = st.columns(3)
    a4.metric("Latest observation", compact_time(latest.get("observed_at")),
              help=local_time(latest.get("observed_at"), timezone_name))
    a5.metric("Observation age", age_label,
              help="Current ≤75 min; delayed >75–120 min; stale >120 min. Independent of fetch status.")
    a6.metric("Feed status", provider_status,
              help="Result of the last Worker fetch, independent of observation age.")
    st.caption(
        f"{max_time_label}: {local_time(max_time, timezone_name)} · "
        f"Latest observation: {local_time(latest.get('observed_at'), timezone_name)}. "
        "Hourly public series. The exact tamax measurement interval and peak time "
        "are not yet verified for this endpoint."
    )

    metar_max = (ground_truth.get("stored_metar_max") or {}).get("value_c")
    daily_gap = ground_truth.get("daily_max_series_gap_c")
    g1, g2, g3 = st.columns(3)
    g1.metric("Stored METAR max", temperature(metar_max, digits=0))
    g2.metric("AEMET physical Tmax", temperature(physical_max.get("value_c")))
    g3.metric("Daily max series gap", temperature(daily_gap))
    st.caption(
        "The daily max series gap is AEMET physical Tmax minus the highest stored "
        "LEMD METAR value. It can combine station, sensor, timing and reporting "
        "differences and is not a calibrated sensor bias."
    )

    physical_shadow = diagnostics["physical_stall"]
    persistence_shadow = diagnostics["metar_bucket_persistence"]
    s1, s2 = st.columns(2)
    s1.metric(
        "Physical stall · SHADOW",
        str(physical_shadow.get("stall_level") or "insufficient_data"),
    )
    s1.caption(str(physical_shadow.get("interpretation") or "—"))
    s2.metric(
        "METAR bucket persistence · SHADOW",
        str(persistence_shadow.get("persistence_state") or "insufficient_data"),
    )
    s2.caption(str(persistence_shadow.get("interpretation") or "—"))
    next_metar_at = persistence_shadow.get("next_nominal_metar_at")
    if next_metar_at:
        s2.caption(f"Next nominal routine METAR: {local_time(next_metar_at, timezone_name)}")
    st.caption(
        "Both diagnostics are uncalibrated RESEARCH ONLY signals. Probability is "
        "intentionally unavailable until sufficient sequential OOS evidence exists; "
        "Champion impact is always 0.0 °C."
    )
    comparisons = ground_truth.get("time_aligned_series_comparisons") or []
    if comparisons:
        with st.expander("Time-aligned AEMET/METAR series comparisons"):
            comparison_rows = []
            for item in comparisons:
                comparison_rows.append(
                    {
                        "METAR time": local_time(
                            item.get("metar_observed_at"), timezone_name
                        ),
                        "METAR °C": item.get("metar_temperature_c"),
                        "AEMET time": local_time(
                            item.get("aemet_observed_at"), timezone_name
                        ),
                        "AEMET °C": item.get("aemet_temperature_c"),
                        "AEMET comparison bucket": item.get("aemet_comparison_bucket_c"),
                        "METAR bucket": item.get("metar_temperature_bucket_c"),
                        "Bucket match": item.get("bucket_match"),
                        "Time gap min": item.get("timestamp_gap_minutes"),
                        "AEMET − METAR K": item.get("aemet_minus_metar_c"),
                    }
                )
            comparison_frame = pd.DataFrame(comparison_rows)
            st.dataframe(
                comparison_frame.style.map(
                    lambda value: "background-color: #7f1d1d; color: #ffffff; font-weight: bold"
                    if value == "DIFF" else "", subset=["Bucket match"],
                ), hide_index=True, width="stretch",
            )
            st.caption(
                "These are nearby readings from distinct data series, not sensor "
                "calibration pairs. AEMET comparison rounding is nearest integer with "
                "exact halves toward +∞ (e.g. 36.5 → 37); METAR buckets are reported "
                "integer temperatures. These are not verified Polymarket buckets."
            )
    st.info(
        "Market bucket boundary unavailable: the Polymarket resolution source and "
        "rounding rule have not been confirmed."
    )

    if provider_status == "failed":
        st.warning(
            "The latest AEMET fetch failed; the last successful physical observation "
            "remains visible. Other providers and the Champion are unaffected."
        )
    if live.get("archive_status") == "partial_failure":
        st.warning("AEMET observations fetched successfully, but some archive writes failed.")
    st.caption(
        "Last successful AEMET fetch: "
        f"{local_time(live.get('last_successful_fetch_at'), timezone_name)} · "
        "last attempt: "
        f"{local_time(live.get('last_attempt_at'), timezone_name)}."
    )

    chart_rows = aemet_curve_rows(
        day,
        metar_records,
        timezone_name=timezone_name,
    )
    if chart_rows:
        chart_spec = {
            "data": {"values": chart_rows},
            "height": 320,
            "layer": [
                {
                    "transform": [
                        {"filter": "datum.series === 'AEMET 3129 (physical)'"}
                    ],
                    "mark": {"type": "line", "point": True, "color": "#e45756"},
                    "encoding": {
                        "x": {
                            "field": "timestamp",
                            "type": "temporal",
                            "title": "Madrid local time",
                            "axis": {"format": "%H:%M"},
                        },
                        "y": {
                            "field": "temperature_c",
                            "type": "quantitative",
                            "title": "Temperature (°C)",
                            "scale": {"zero": False},
                        },
                        "tooltip": [
                            {"field": "timestamp", "type": "temporal", "title": "Time"},
                            {
                                "field": "temperature_c",
                                "type": "quantitative",
                                "title": "AEMET °C",
                                "format": ".1f",
                            },
                        ],
                    },
                },
                {
                    "transform": [
                        {"filter": "datum.series === 'LEMD METAR (integer)'"}
                    ],
                    "mark": {
                        "type": "point",
                        "filled": True,
                        "shape": "diamond",
                        "size": 65,
                        "color": "#4c78a8",
                    },
                    "encoding": {
                        "x": {"field": "timestamp", "type": "temporal"},
                        "y": {"field": "temperature_c", "type": "quantitative"},
                        "tooltip": [
                            {"field": "timestamp", "type": "temporal", "title": "Time"},
                            {
                                "field": "temperature_c",
                                "type": "quantitative",
                                "title": "METAR °C",
                                "format": ".0f",
                            },
                        ],
                    },
                },
                {
                    "transform": [
                        {"filter": "datum.series === 'AEMET physical Tmax'"}
                    ],
                    "mark": {
                        "type": "point",
                        "filled": True,
                        "shape": "triangle-up",
                        "size": 180,
                        "color": "#f2cf5b",
                        "stroke": "#7a5b00",
                    },
                    "encoding": {
                        "x": {"field": "timestamp", "type": "temporal"},
                        "y": {"field": "temperature_c", "type": "quantitative"},
                        "tooltip": [
                            {"field": "timestamp", "type": "temporal", "title": "Tmax report time"},
                            {
                                "field": "temperature_c",
                                "type": "quantitative",
                                "title": "Physical Tmax °C",
                                "format": ".1f",
                            },
                        ],
                    },
                },
            ],
        }
        st.vega_lite_chart(chart_spec, width="stretch")
    else:
        st.info("No AEMET curve observations are available for this date.")

    st.caption(
        "AEMET 3129 is an independent physical station series with decimal values. "
        "It may differ from the LEMD METAR sensor, site, timing or processing. It does "
        "not replace LEMD METAR and is not used as the Polymarket resolution Actual "
        "until the market source and rounding rule are confirmed. This panel "
        "updates every five minutes without recalculating the Champion."
    )


if not settings.database_url.startswith(("postgres://", "postgresql://")):
    st.error(
        "Safety stop: this Madrid deployment requires the pooled Neon PostgreSQL "
        "DATABASE_URL in Streamlit Secrets. A local SQLite fallback is intentionally "
        "not used in production."
    )
    st.stop()

@st.cache_resource(show_spinner=False)
def initialize_cockpit_database():
    init_db()


try:
    initialize_cockpit_database()
except Exception as exc:
    st.error(
        "Database connection failed. Check DATABASE_URL in Streamlit Secrets. "
        f"Technical detail: {type(exc).__name__}: {exc}"
    )
    st.stop()

catalog = trading_airports()
if set(catalog) != {"LEMD"}:
    st.error("Safety stop: this deployment must contain LEMD as its only trading airport.")
    st.stop()

airport_code = "LEMD"
airport = catalog[airport_code]
timezone_name = str(airport["timezone"])
local_today = datetime.now(ZoneInfo(timezone_name)).date()

st.title("Weatherman Madrid")
st.caption(
    "App v1.0.27 · Engine v10.7.11 · protected forecast baseline v10.7.10 · cadence-aware model "
    "freshness · Neon/PostgreSQL persistence"
)

target = st.sidebar.date_input("Target date", value=local_today)
st.sidebar.caption("All displayed operational times use Europe/Madrid local time.")

if st.sidebar.button("Refresh Madrid now", type="primary", use_container_width=True):
    manual_refresh_started = time.perf_counter()
    try:
        with st.spinner("Refreshing models, METAR, TAF and Polymarket…"):
            refresh_result = collect_live_trading_refresh(airport_code, target)
            invalidate_cockpit_cache(target, airport_code, timezone_name)
            checkpoint_started = time.perf_counter()
            collect_research_checkpoints(
                [airport_code],
                window_minutes=35,
                catchup_hours=48,
                sync_universe=False,
            )
            checkpoint_elapsed_seconds = time.perf_counter() - checkpoint_started
    except Exception as exc:
        st.sidebar.error(f"Refresh failed: {type(exc).__name__}: {exc}")
    else:
        invalidate_cockpit_cache(target, airport_code, timezone_name)
        errors = dict(refresh_result.get("errors") or {})
        message = (
            f"Completed in {time.perf_counter() - manual_refresh_started:.1f}s · "
            f"providers {float(refresh_result.get('provider_elapsed_seconds', 0)):.1f}s · "
            f"Neon {float(refresh_result.get('storage_elapsed_seconds', 0)):.1f}s · "
            f"checkpoint {checkpoint_elapsed_seconds:.1f}s · "
            f"models refreshed {int(refresh_result.get('models_refreshed', 0))} · "
            f"manual-live saved "
            f"{int(refresh_result.get('manual_live_snapshots', 0))} · "
            f"Meteoblue {refresh_result.get('meteoblue_status', 'not configured')}"
        )
        if errors:
            st.sidebar.warning(message + " · failed: " + ", ".join(sorted(errors)))
        else:
            st.sidebar.success(message)

current_data = load_madrid_data(target, airport_code, timezone_name)
history_data = load_madrid_history(target, airport_code)
data = combine_cockpit_data(current_data, history_data)
analog_promotion_report = build_analog_promotion_report(
    data["variants"], data["actuals"], timezone_name=timezone_name,
    oos_start_date=settings.regime_memory_oos_start_date, snapshots=data["snapshots"],
)
metar_curve_records = filter_metar_day(
    data["observations"][["observed_at", "temp_c"]].to_dict("records")
    if not data["observations"].empty else [], target, timezone_name,
)
markets = latest_market_frame(data["markets"])
now = datetime.now(timezone.utc)
nowcast = build_current_live_nowcast(
    airport=airport,
    target=target,
    captured_at=now,
    forecasts=data["forecasts"],
    actuals=data["actuals"],
    observations=data["observations"],
    hourly=data["hourly"],
    markets=markets,
    tafs=data["tafs"],
    snapshots=data["snapshots"],
    variants=data["variants"],
)

# A transient provider/cache race must not collapse the whole cockpit to the
# independent AEMET fragment. Keep the last successful in-session rendering for
# the same target, visibly marked as retained; this never writes or recalculates
# the forecast and disappears when the browser session ends.
nowcast, nowcast_calculated_at, retained_nowcast = retained_view(
    target, nowcast, st.session_state.get('last_successful_madrid_nowcast'), now,
)
if nowcast is not None and not retained_nowcast:
    st.session_state["last_successful_madrid_nowcast"] = (target, nowcast, nowcast_calculated_at)

checkpoint_labels = [
    str(item["label"]) for item in airport.get("decision_checkpoints_local") or []
]
fixed_checkpoint_table = checkpoint_rows(
    data["snapshots"],
    data["variants"],
    target=target,
    zone=timezone_name,
    labels=checkpoint_labels,
)
winter_journal = load_winter_checkpoint_journal() if target.month in WINTER_MONTHS else None
winter_view = winter_view_for_target(winter_journal, target)
early13_views = early13_components(winter_view) if target.month in WINTER_MONTHS else {}
fixed_checkpoint_table = append_winter_checkpoint(fixed_checkpoint_table, winter_view, target)
v11_shadow_view = table_view_for_target(target, live=load_v11_shadow_journal())
v11_components = component_views(v11_shadow_view)
for column, component in v11_components.items():
    fixed_checkpoint_table[column] = [
        checkpoint_shadow_value(component, label) for label in fixed_checkpoint_table["Checkpoint"]
    ]
if target.month in WINTER_MONTHS:
    fixed_checkpoint_table = append_early13_columns(fixed_checkpoint_table, winter_view)
v11_paired_champion = stored_late_champion(data["variants"], target)

render_winter_checkpoint(st, winter_journal, target)

if nowcast is None:
    st.warning(
        "No Champion can be built: fewer than two fresh model sources are available. "
        "Stale sources are excluded rather than silently reused. The independent AEMET "
        "panel and stored checkpoint evidence remain visible; current Forecast and Trading "
        "Desk sections return after a successful 'Refresh Madrid now'. No automatic provider "
        "refresh is triggered on page open."
    )
    st.dataframe(
        fixed_checkpoint_table,
        hide_index=True,
        width="stretch",
    )
    st.caption(v11_shadow_view["caption"])
    render_analog_promotion_gate(analog_promotion_report)
    render_aemet_station_panel(target, metar_curve_records, timezone_name)
    st.stop()

if retained_nowcast:
    st.warning(
        "Current rebuild was temporarily unavailable. The cockpit retains the last "
        "successful in-session Madrid forecast; use Refresh Madrid now before acting."
    )

champion_probabilities = dict(nowcast.probabilities)
probability_calibration = build_probability_calibration(
    data["snapshots"],
    data["variants"],
    data["actuals"],
    current_probabilities=champion_probabilities,
    target=target,
    captured_at=now,
    observed_floor=nowcast.observed_max,
    hours_to_peak=nowcast.hours_to_peak,
    timezone_name=timezone_name,
)
probabilities = (
    probability_calibration.probabilities
    if probability_calibration.probabilities
    else champion_probabilities
)
probability_assessment = assess_trade_probability(
    nowcast,
    now,
    calibration_gate_passed=probability_calibration.available,
    post_peak_gate_passed=probability_calibration.available,
)
market_conflict = detect_market_model_conflict(probabilities, markets)
material_adjustments = {
    name: value
    for name, value in nowcast.adjustment_contributions.items()
    if name != "total" and abs(float(value)) >= 0.05
}
trade_decision = build_trade_decision(
    probabilities=probabilities,
    markets=markets,
    forecast_confidence=nowcast.forecast_confidence,
    day_status=nowcast.day_status,
    metar_pending=nowcast.metar_pending,
    market_model_conflict=market_conflict.is_conflict,
    forecast_stale=nowcast.forecast_data_stale,
    # Stored signal probabilities predate this calibration layer and are not
    # comparable to the calibrated current distribution.
    previous_probabilities={},
    live_signals=[
        f"{name.replace('_', ' ')} {float(value):+.2f} °C"
        for name, value in sorted(
            material_adjustments.items(), key=lambda item: abs(float(item[1])), reverse=True
        )[:3]
    ],
    recommendations_enabled=(
        settings.edge_recommendations_enabled and probability_calibration.available
    ),
)

if nowcast.forecast_data_stale:
    st.error("MODEL DATA STALE · do not use for a trading decision.")
elif nowcast.metar_pending:
    st.error("METAR DUE · wait for the routine report before deciding.")
elif nowcast.stale_models:
    st.warning("Excluded stale models: " + ", ".join(nowcast.stale_models))

if not probability_assessment.available:
    st.error(
        "TRADE PROBABILITY UNAVAILABLE · "
        + probability_assessment.explanation
        + (
            " Blockers: " + "; ".join(probability_calibration.blockers[:3]) + "."
            if probability_calibration.blockers
            else ""
        )
    )

top_bucket = max(probabilities, key=probabilities.get)
top_probability = float(probabilities[top_bucket])
champion_top_bucket = max(champion_probabilities, key=champion_probabilities.get)
champion_top_probability = float(champion_probabilities[champion_top_bucket])

st.subheader("1 · Current Madrid decision state")
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Champion expectation (center)", temperature(nowcast.final_forecast_mean, digits=2))
m1.caption(f"Modal bucket {champion_top_bucket} °C · {champion_top_probability:.1%}")
m2.metric("Latest METAR", temperature(nowcast.current_observed_temp))
m3.metric("METAR max so far", temperature(nowcast.observed_max, digits=0))
m4.metric(
    "Temperature trend",
    f"{float(nowcast.heating_rate):+.1f} °C/h" if nowcast.heating_rate is not None else "—",
)
first_live_row = fixed_checkpoint_table[
    fixed_checkpoint_table.Checkpoint.eq("First Live @12:00")
]
m5.metric(
    "First Live @12:00",
    str(first_live_row.iloc[0]["Modal bucket"]) if not first_live_row.empty else "—",
)
m5.caption(
    str(first_live_row.iloc[0].Recorded) if not first_live_row.empty else "not stored yet"
)
st.caption(
    f"{'Retained forecast originally calculated' if retained_nowcast else 'Live forecast calculated'} "
    f"{local_time(nowcast_calculated_at, timezone_name, seconds=True)} · target {target} · latest METAR used "
    f"{local_time(nowcast.latest_observation_at, timezone_name)} · "
    f"day status: {nowcast.day_status.label}."
)
st.caption('The live calculation and stored 12:00/16:00 checkpoints have different timestamps; '
           'the expectation is not the modal integer bucket.')
render_champion_trace(nowcast)

left, right = st.columns([1.1, 1.3])
with left:
    st.markdown("**Forecast chain**")
    st.dataframe(
        pd.DataFrame(
            [
                {"Stage": "Raw ensemble", "Forecast": temperature(nowcast.raw_model_mean)},
                {"Stage": "Bias-corrected", "Forecast": temperature(nowcast.corrected.mean)},
                {
                    "Stage": "Live weather-adjusted",
                    "Forecast": temperature(nowcast.metar_conditioned_mean),
                },
                {"Stage": "Champion", "Forecast": temperature(nowcast.final_forecast_mean)},
            ]
        ),
        hide_index=True,
        width="stretch",
    )
with right:
    st.markdown("**Champion reliability by fixed checkpoint**")
    reliability = checkpoint_reliability(
        data["snapshots"], data["actuals"], data["variants"]
    )
    shown = reliability.copy()
    shown["Modal-bucket hit"] = shown.modal_bucket_hit.map(percentage)
    shown["Center-bucket hit"] = shown.center_bucket_hit.map(percentage)
    shown["Within ±1 K"] = shown.within_1c.map(percentage)
    shown["MAE"] = shown.mae.map(
        lambda value: f"{float(value):.2f} K" if pd.notna(value) else "—"
    )
    shown["Bias"] = shown.bias.map(
        lambda value: f"{float(value):+.2f} K" if pd.notna(value) else "—"
    )
    shown["Through"] = shown.data_through.map(
        lambda value: value.strftime("%d.%m.%Y") if value else "—"
    )
    st.dataframe(
        shown[[
            "checkpoint", "Modal-bucket hit", "Center-bucket hit", "Within ±1 K",
            "MAE", "Bias", "n", "Through",
        ]].rename(
            columns={"checkpoint": "Checkpoint", "n": "N"}
        ),
        hide_index=True,
        width="stretch",
    )
    with st.expander("Why does N increase or stay unchanged?", expanded=False):
        coverage = shown[
            [
                "checkpoint",
                "scheduled_days",
                "reconstructed_days",
                "late_post_peak_days",
                "missing_days",
                "provisional_days",
            ]
        ].rename(
            columns={
                "checkpoint": "Checkpoint",
                "scheduled_days": "Scheduled/final",
                "reconstructed_days": "Reconstructed",
                "late_post_peak_days": "Late/post-peak",
                "missing_days": "Missing",
                "provisional_days": "Provisional Actuals",
            }
        )
        st.dataframe(coverage, hide_index=True, width="stretch")
        st.caption(
            "N increases only for a final station Actual paired with a scheduled, "
            "pre-peak checkpoint. Reconstructed, late/post-peak, missing and provisional "
            "days stay visible but are not counted. Modal-bucket hit uses only the "
            "Champion probabilities stored at that checkpoint; it is never reconstructed "
            "from the numerical center."
        )

render_analog_promotion_gate(analog_promotion_report)

st.subheader("2 · Fixed decision checkpoints")
st.dataframe(
    fixed_checkpoint_table,
    hide_index=True,
    width="stretch",
)
st.caption(v11_shadow_view["caption"])

st.subheader("3 · Calibrated trading probabilities")
shadow_probabilities = probability_assessment.shadow_probabilities
relevant_buckets = sorted(
    set(probabilities) | set(champion_probabilities) | set(shadow_probabilities)
    | set(v11_shadow_view["probabilities"]) | set(v11_paired_champion)
    | set(winter_view["probabilities"])
    | {b for component in early13_views.values() for b in component["probabilities"]}
)
bucket_rows = []
for bucket in relevant_buckets:
    row = {
        "Bucket": f"{int(bucket)} °C",
        (
            "Trading probability"
            if probability_calibration.available
            else "Provisional calibrated estimate"
        ): percentage(probabilities.get(bucket), digits=1),
        "Champion model mass": percentage(
            champion_probabilities.get(bucket), digits=1
        ),
        "Champion · stored Late 16:00": bucket_shadow_value({"probabilities": v11_paired_champion}, bucket),
        **({"Winter Live · 13:00": bucket_shadow_value(winter_view, bucket)} if target.month in WINTER_MONTHS else {}),
        **{column: bucket_shadow_value(component, bucket) for column, component in v11_components.items()},
        **{column: bucket_shadow_value(component, bucket) for column, component in early13_views.items()},
    }
    if probability_assessment.post_peak:
        row["Post-Peak Shadow mass · not released"] = percentage(
            shadow_probabilities.get(bucket), digits=1
        )
    bucket_rows.append(row)
st.dataframe(pd.DataFrame(bucket_rows), hide_index=True, width="stretch")
st.caption(v11_shadow_view["caption"])
st.caption(
    f"Calibrated trading modal: {top_bucket} °C ({top_probability:.1%}) · "
    f"Production Champion modal: {champion_top_bucket} °C "
    f"({champion_top_probability:.1%} uncalibrated model mass). "
    f"Calibration {probability_calibration.version}, "
    f"{probability_calibration.checkpoint}, {probability_calibration.cohort}: "
    f"{probability_calibration.evidence_days} evidence days, "
    f"{probability_calibration.validation_days} walk-forward validation days, "
    f"Brier gain {percentage(probability_calibration.brier_gain, digits=1)}."
)
if not probability_calibration.available:
    st.warning(
        "The calibrated estimate is visible for evaluation, but it is not trade-grade yet. "
        "NO BET remains active: " + "; ".join(probability_calibration.blockers)
    )
if probability_assessment.post_peak:
    champion_tail = probability_assessment.champion_upper_tail_probability
    shadow_tail = probability_assessment.shadow_upper_tail_probability
    st.warning(
        "Post-Peak Upper-Tail guard active · Champion mass above the observed maximum: "
        f"{percentage(champion_tail, digits=1)} · Post-Peak Shadow: "
        f"{percentage(shadow_tail, digits=1)}. The Shadow has only "
        f"{probability_assessment.shadow_evidence_days}/"
        f"{probability_assessment.shadow_required_days} required OOS days and is shown "
        "for comparison only."
    )

render_aemet_station_panel(target, metar_curve_records, timezone_name)

with st.expander("Trading context · research only", expanded=False):
    c1, c2, c3, c4 = st.columns(4)
    safe_trade_status = (
        trade_decision.status if probability_assessment.available else "NO BET"
    )
    c1.metric("Status", safe_trade_status)
    c2.metric("Selected bucket", trade_decision.bucket_label or "—")
    c3.metric("YES ask", percentage(trade_decision.buy_price, digits=1))
    c4.metric(
        "Trade edge",
        percentage(trade_decision.edge, digits=1)
        if probability_assessment.available
        else "Unavailable",
    )
    for blocker in trade_decision.blockers:
        st.write(f"• {blocker}")
    if not probability_assessment.available:
        st.write(f"• Probability blocker: {probability_assessment.explanation}")
        for blocker in probability_calibration.blockers:
            st.write(f"• Calibration gate: {blocker}")
    st.caption(
        "Forecast confidence describes the weather forecast information set, not the "
        "certainty of one specific bet. Edge and wagering remain RESEARCH ONLY."
    )

render_research_tracks(
    nowcast=nowcast,
    snapshots=data["snapshots"],
    variants=data["variants"],
    actuals=data["actuals"],
    markets=markets,
    forecasts=data["forecasts"],
    forward_shadow_journal=fetch_forward_shadow_journal(
        normalized_public_base_url(settings.aemet_public_base_url)
    ),
    target=target,
    now=now,
    zone=timezone_name,
)

with st.expander("Model, TAF and Meteoblue diagnostics", expanded=False):
    if not nowcast.model_freshness.empty:
        freshness = nowcast.model_freshness.copy()
        display_columns = [
            column
            for column in ["model", "max_temp_c", "age_minutes", "is_fresh", "source"]
            if column in freshness
        ]
        st.dataframe(freshness[display_columns], hide_index=True, width="stretch")
    if st.checkbox("Load provider call details", value=False):
        details = load_cockpit_details(target, airport_code, timezone_name, "providers")
        calls = details["provider_calls"].copy()
        calls["Attempted"] = calls.attempted_at.map(
            lambda value: local_time(value, timezone_name)
        )
        st.markdown("**Meteoblue checkpoint calls**")
        st.dataframe(
            calls[["checkpoint_label", "Attempted", "status", "rows_written"]].rename(
                columns={
                    "checkpoint_label": "Checkpoint",
                    "status": "Status",
                    "rows_written": "Rows",
                }
            ),
            hide_index=True,
            width="stretch",
        )
    if not data["tafs"].empty:
        latest_taf = data["tafs"].sort_values("issue_time").iloc[-1]
        st.markdown("**Latest TAF**")
        st.code(str(latest_taf.raw_taf))
        st.caption(
            f"Issued {local_time(latest_taf.issue_time, timezone_name)} · TAF remains a "
            "separate forecast stage."
        )

with st.expander("Historical detail data and transfer diagnostics", expanded=False):
    st.dataframe(transfer_diagnostics(current=current_data, history=history_data),
                 hide_index=True, width="stretch")
    st.caption("Five-minute read cache. Payload sizes are in-memory estimates, not Neon "
               "network-transfer measurements. Opening this panel adds no database reads.")
    if st.checkbox("Load full historical snapshots and variants", value=False):
        history_details = load_cockpit_details(target, airport_code, timezone_name, "history")
        for name, frame in history_details.items():
            st.markdown(f"**{name}**")
            st.dataframe(frame, hide_index=True, width="stretch")

with st.expander("Terminology and evidence glossary", expanded=False):
    st.markdown(
        "- **Scheduled:** fixed checkpoint captured within its allowed operational window, "
        "using only information available by the target time.\n"
        "- **Reconstructed:** generated later from causally eligible stored inputs. It is not "
        "counted as genuine sequential OOS evidence.\n"
        "- **Late/post-peak:** the checkpoint occurred after the modeled or observed peak.\n"
        "- **Missing:** no usable checkpoint exists.\n"
        "- **N:** final station Actuals paired with scheduled, pre-peak checkpoints only."
    )
    for label, description in EVIDENCE_GLOSSARY.items():
        st.write(f"**{label}:** {description}")
    for label, description in FRESHNESS_GLOSSARY.items():
        st.write(f"**{label}:** {description}")

st.caption(
    "Fixed Madrid checkpoints: D−1 @20:00 · D0 @09:00 · First Live @12:00 · "
    "Late Live @16:00. Additional winter research checkpoint @13:00 (December–February). "
    "Meteoblue is attempted once per original checkpoint window, maximum four "
    "times per local day."
)
