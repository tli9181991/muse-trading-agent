from app.config import env
from app.providers.news import digest
from app.services.clock import iso


def queue(repo, task, providers, now):
    settings = repo.settings()
    available = {"qwen": settings.enable_qwen or env.app_mode == "demo",
                 "gemini": settings.enable_gemini or env.app_mode == "demo", "muse": True}
    if not all(available[provider] for provider in providers):
        raise ValueError("Enable the selected providers before comparison")
    key = digest(task["id"] + ":" + ",".join(sorted(providers)))
    results = []
    for provider in providers:
        task_id = f"arena:{key}:{provider}"
        existing = repo.get("ResearchTask", task_id)
        if existing:
            results.append(existing)
            continue
        if provider in {"qwen", "gemini"} and not getattr(settings, "enable_" + provider):
            provider = "mock-" + provider
        status = "manual" if provider == "muse" else "queued"
        results.append(repo.put("ResearchTask", task_id, iso(now), {
            "event_id": task["event_id"], "version": task["version"], "mode": "verification",
            "provider": provider, "attempts": 0, "packet": task["packet"], "arena_id": key}, status))
    return {"arena_id": key, "tasks": results}


def compare(repo, key):
    tasks = [task for task in repo.list("ResearchTask", limit=None) if task.get("arena_id") == key]
    reports = [repo.get("ResearchReport", t["report_id"]) for t in tasks if t.get("report_id")]
    stocks = [set(r["candidate_tickers"]) for r in reports]
    themes = [{t["theme_name"] for t in r["themes"]} for r in reports]
    return {"tasks": tasks, "reports": reports,
            "common_candidates": sorted(set.intersection(*stocks)) if stocks else [],
            "different_candidates": sorted(set.union(*stocks) - set.intersection(*stocks)) if stocks else [],
            "common_themes": sorted(set.intersection(*themes)) if themes else [],
            "different_themes": sorted(set.union(*themes) - set.intersection(*themes)) if themes else [],
            "evidence_coverage": [{"provider": r["provider"], "evidence_items": len(r["evidence"]),
                                   "sources": len(r["sources"])} for r in reports],
            "classifications": {r["provider"]: r["classification"] for r in reports}}
