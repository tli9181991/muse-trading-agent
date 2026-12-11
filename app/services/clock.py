from datetime import UTC, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xc
import pandas as pd

NY = ZoneInfo("America/New_York")
HK = ZoneInfo("Asia/Hong_Kong")


def utcnow():
    return datetime.now(UTC)


def iso(value):
    return value.astimezone(UTC).isoformat()


@lru_cache
def calendar():
    return xc.get_calendar("XNYS", start="1990-01-01", end="2050-12-31")


def session_bounds(now):
    label = pd.Timestamp(now.astimezone(NY).date())
    cal = calendar()
    if not cal.is_session(label):
        return None
    return cal.session_open(label).to_pydatetime(), cal.session_close(label).to_pydatetime()


def is_open(now):
    bounds = session_bounds(now)
    return bool(bounds and bounds[0] <= now < bounds[1])


def latest_completed(now):
    cal = calendar()
    session = cal.date_to_session(pd.Timestamp(now.astimezone(NY).date()), direction="previous")
    if cal.session_close(session) > now:
        session = cal.previous_session(session)
    return session.date().isoformat()
