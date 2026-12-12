import argparse
import json
import logging
from time import monotonic, sleep

from dotenv import load_dotenv

from app.config import Settings
from app.providers.news import MockNewsProvider, ingest
from app.services.clock import iso
from app.strategies.engine import indicators

from .research import REPLAY_TIME, Research
from .server import open_store


def poll(store, scenario="breaking"):
    settings = Settings()
    signal = indicators(Research(store).bars("NVDA", "5m", 78), settings)
    if not signal["breakout"] or signal["relative_volume"] < settings.relative_volume:
        return {"queued": 0, "duplicates": 0, "simulated": True}
    now = REPLAY_TIME
    articles = MockNewsProvider(scenario).collect(now, now)
    with store.transaction(write=True) as repo:
        events, duplicates = ingest(repo, articles, now, settings)
        queued = 0
        for event in events:
            if not event["material"]:
                continue
            task_id = f"{event['id']}:{event['version']}:deep"
            repo.put("ResearchTask", task_id, iso(now), {
                "event_id": event["id"], "version": event["version"], "mode": "deep",
                "provider": "manual", "attempts": 0, "title": event["title"], "ticker": "NVDA",
                "packet": {"event": event, "technical_evidence": signal},
            }, "manual")
            queued += 1
    return {"queued": queued, "duplicates": duplicates, "simulated": True}


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Poll for significant simulated market events")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    store = open_store()
    while True:
        started = monotonic()
        try:
            print(json.dumps(poll(store)), flush=True)
        except Exception:
            if args.once:
                raise
            logging.exception("Monitoring poll failed")
        if args.once:
            break
        sleep(max(0, 300 - (monotonic() - started)))


if __name__ == "__main__":
    main()
