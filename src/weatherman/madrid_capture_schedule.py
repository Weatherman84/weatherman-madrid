"""Early operational preparation; forecast window and cutoff stay unchanged."""
from datetime import datetime, timedelta, timezone
import time

from .madrid_late_shadow_model import ZONE, cutoff, instant
from .shadow_capture_health import CaptureRejected


def preparation_due(now):
    at = instant(now)
    cut = cutoff(at.astimezone(ZONE).date())
    return cut-timedelta(minutes=25) <= at < cut


def wait_until(at, *, clock=lambda: datetime.now(timezone.utc), sleeper=time.sleep):
    while True:
        remaining = (instant(at)-instant(clock())).total_seconds()
        if remaining <= 0:
            return
        sleeper(min(20., remaining))


def prepare_models(day, *, fetch, revalidate, clock=lambda: datetime.now(timezone.utc), sleeper=time.sleep):
    cut = cutoff(day)
    # A reliable 15:37 collector/feed trigger may arrive early. Prepare sources
    # from 15:45; never emit the forecast until the original 15:50 window opens.
    wait_until(cut-timedelta(minutes=15), clock=clock, sleeper=sleeper)
    last = None
    for _ in range(2):
        if instant(clock()) >= cut-timedelta(seconds=90):
            raise CaptureRejected('insufficient_capture_time', 'Preparation did not finish in time')
        try:
            bundle = fetch(day, clock=clock)
            wait_until(cut-timedelta(minutes=10), clock=clock, sleeper=sleeper)
            return revalidate(bundle, clock=clock)
        except CaptureRejected as exc:
            last = exc
    raise last
