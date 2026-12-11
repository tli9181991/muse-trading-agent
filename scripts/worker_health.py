from datetime import datetime, timedelta

from app.database import Store
from app.services.clock import utcnow

with Store().transaction() as repo:
    heartbeat = repo.get("AgentRun", "worker")
    if not heartbeat or utcnow() - datetime.fromisoformat(heartbeat["at"]) > timedelta(minutes=4):
        raise SystemExit(1)