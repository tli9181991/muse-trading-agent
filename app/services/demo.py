from datetime import datetime, timedelta

import pandas as pd

from app.config import env
from app.services.clock import NY, calendar, iso, latest_completed, session_bounds, utcnow


def effective_now(repo):
    replay = repo.get("ApplicationSetting", "demo_clock")
    return datetime.fromisoformat(replay["value"]) if replay and env.app_mode == "demo" else utcnow()


def advance(store, scenario):
    with store.transaction(write=True) as repo:
        if env.app_mode != "demo":
            return utcnow()
        marker = repo.get("ApplicationSetting", "demo_clock")
        if marker:
            prior = datetime.fromisoformat(marker["value"])
            bounds = session_bounds(prior)
            now = prior + timedelta(minutes=5)
            if not bounds or now > bounds[1]:
                session = calendar().date_to_session(pd.Timestamp(prior.astimezone(NY).date()), direction="previous")
                now = calendar().session_open(calendar().next_session(session)).to_pydatetime() + timedelta(minutes=30)
        else:
            session = pd.Timestamp(latest_completed(utcnow()))
            now = calendar().session_open(session).to_pydatetime() + timedelta(minutes=30)
        if scenario in {"stop", "target"}:
            bounds = session_bounds(now)
            now = min(bounds[1], max(now, bounds[0] + timedelta(minutes=50)))
        repo.put("ApplicationSetting", "demo_clock", iso(now), {"value": iso(now)})
        return now
