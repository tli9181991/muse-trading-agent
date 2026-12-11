from datetime import datetime, timedelta
from time import monotonic

from app.config import env
from app.providers.ai import GeminiAIProvider, MockAIProvider, MuseResearchProvider, QwenAIProvider, prompt
from app.providers.news import digest, normalized
from app.services.clock import NY, iso


def priority(settings, novelty, materiality, confirmation, relevance, credibility, override=False):
    score = round(100 * sum(w * max(0, min(1, v)) for w, v in zip(
        settings.priority_weights, (novelty, materiality, confirmation, relevance, credibility))))
    return max(score, settings.deep_threshold) if override else score


def route(repo, events, settings, now):
    tasks = repo.list("ResearchTask", limit=None)
    local = now.astimezone(NY)
    today = [t for t in tasks if datetime.fromisoformat(t["at"]).astimezone(NY).date() == local.date()]
    for event in events:
        score = event["score"]
        if score < settings.classify_threshold:
            continue
        mode = "deep" if score >= settings.deep_threshold else "classify"
        key = f"{event['id']}:{event['version']}:{mode}"
        related = [t for t in tasks if t.get("event_id") == event["id"] and t["mode"] == mode]
        if repo.get("ResearchTask", key) or any(
            now - datetime.fromisoformat(t["at"]) < timedelta(minutes=settings.cooldown_minutes)
            for t in related
        ):
            continue
        used = sum(t["mode"] == mode for t in today)
        maximum = (settings.max_deep_research_tasks_per_day + (
            settings.emergency_reserve if event["material"] else 0)) if mode == "deep" else settings.max_classifications
        if used >= maximum:
            repo.put("AuditLog", f"budget:{key}", iso(now), {"message": "Research task budget exhausted",
                                                             "severity": "warning", "event_id": event["id"]})
            continue
        if mode == "classify":
            provider = "qwen" if settings.enable_qwen else "mock-qwen" if env.app_mode == "demo" else "manual"
        elif env.muse_mode == "mock" and env.app_mode == "demo":
            provider = "mock-muse"
        elif settings.enable_fallback and settings.enable_gemini:
            provider = "gemini"
        elif settings.enable_fallback and settings.enable_qwen:
            provider = "qwen"
        else:
            provider = "muse"
        articles = [repo.get("NewsArticle", aid) for aid in event["article_ids"][-5:]]
        evidence = [{**article, "summary": article["summary"][:1800]} for article in articles if article]
        packet = {"event": event, "articles": evidence,
                  "themes": [t for t in repo.list("MarketTheme", 30)
                             if set(t["candidate_tickers"]).intersection(event["tickers"])][:4]}
        task = repo.put("ResearchTask", key, iso(now), {"event_id": event["id"], "version": event["version"],
                        "mode": mode, "provider": provider, "attempts": 0, "packet": packet},
                        "manual" if provider in {"muse", "manual"} else "queued")
        today.append(task)
        tasks.append(task)


def export(task):
    packet = task["packet"]
    return {"task_id": task["id"], "event_id": task["event_id"], "evidence": packet,
            "prompt": prompt(packet) + "\nWrap your result with task_id " + task["id"] +
            " and event_id " + task["event_id"] + " in an object with a result field."}


def save_result(repo, result, provider, now, task=None, session=None):
    data = result.model_dump(mode="json")
    key = digest(f"{task['id'] if task else session}:{provider}:{iso(now)}")
    report = repo.put("ResearchReport", key, iso(now), {**data, "provider": provider,
                      "market_session": session, "task_id": task["id"] if task else None,
                      "event_id": task["event_id"] if task else None,
                      "simulated": env.app_mode == "demo" or provider.startswith("mock")}, "validated")
    if task:
        repo.put("ResearchTask", task["id"], task["at"], {**task, "report_id": key}, "completed")
    for source in data["sources"]:
        repo.put("ResearchSource", digest(key + source["url"]), iso(now), {**source, "report_id": key})
    for item in ([] if task and task.get("arena_id") else data["themes"]):
        theme_id = digest(normalized(item["theme_name"]))
        previous = repo.get("MarketTheme", theme_id)
        event_ids = set(previous["supporting_event_ids"] if previous else [])
        if task:
            event_ids.add(task["event_id"])

        repo.put("MarketTheme", theme_id, iso(now), {**item, "theme_id": theme_id,
                 "first_seen_at": previous["first_seen_at"] if previous else iso(now),
                 "last_updated_at": iso(now), "supporting_event_ids": sorted(event_ids)})
        if task:
            repo.put("ThemeEventMapping", f"{theme_id}:{task['event_id']}", iso(now),
                     {"theme_id": theme_id, "event_id": task["event_id"]})
        for ticker in item["candidate_tickers"]:
            mapping_id = f"{theme_id}:{ticker}"
            if repo.get("ThemeStockMapping", mapping_id) is None:
                repo.put("ThemeStockMapping", mapping_id, iso(now), {"theme_id": theme_id, "ticker": ticker,
                         "provider": provider, "lifecycle_stage": item["lifecycle_stage"]})
    return report


def claim(store, now):
    with store.transaction(write=True) as repo:
        settings = repo.settings()
        for task in reversed(repo.list("ResearchTask", limit=None)):
            if task["status"] == "running" and datetime.fromisoformat(task["started"]) > now - timedelta(minutes=2):
                continue
            if task["status"] not in {"queued", "running"}:
                continue
            attempts = task["attempts"]
            if attempts >= settings.research_retries:
                repo.put("ResearchTask", task["id"], task["at"], task, "manual")
                continue
            if task["status"] == "queued" and task.get("retry_at") and task["retry_at"] > iso(now):
                continue
            if task["provider"] in {"qwen", "gemini"}:
                day = now.astimezone(NY).date()
                week = day - timedelta(days=day.weekday())
                usage = repo.list("TokenUsage", limit=None)
                daily_cost = sum(u.get("estimated_cost") or 0 for u in usage
                                 if datetime.fromisoformat(u["at"]).astimezone(NY).date() == day)
                weekly_tokens = sum(u.get("budget_tokens") or 0 for u in usage
                                    if datetime.fromisoformat(u["at"]).astimezone(NY).date() >= week)
                # Reserve the output bound plus a UTF-8 byte bound for the input.
                estimated_tokens = len(prompt(task["packet"]).encode()) + 1800
                estimated_cost = estimated_tokens * settings.estimated_cost_per_1m_tokens / 1_000_000
                if ((task["provider"] == "qwen" and not settings.enable_qwen)
                    or (task["provider"] == "gemini" and not settings.enable_gemini)
                    or settings.estimated_cost_per_1m_tokens <= 0
                    or weekly_tokens + estimated_tokens > settings.weekly_token_budget
                    or daily_cost + estimated_cost > settings.daily_cost_budget):
                    repo.put("ResearchTask", task["id"], task["at"], {**task, "reason": "provider_or_budget"}, "manual")
                    continue
            else:
                estimated_tokens = estimated_cost = None
            started = repo.put("ResearchTask", task["id"], task["at"],
                               {**task, "attempts": attempts + 1, "started": iso(now)}, "running")
            usage_key = f"{task['id']}:{attempts + 1}"
            repo.put("TokenUsage", usage_key, iso(now), {
                "provider": task["provider"], "estimated_cost": estimated_cost,
                "budget_tokens": estimated_tokens, "actual_cost": None, "total_tokens": None}, "started")
            return started, settings, usage_key
    return None


def research_once(store, now):
    claimed = claim(store, now)
    if not claimed:
        return False
    task, settings, usage_key = claimed
    name = task["provider"]
    started = monotonic()
    try:
        factory = {"qwen": lambda: QwenAIProvider(settings, task["mode"]),
                   "gemini": lambda: GeminiAIProvider(settings),
                   "mock-qwen": MockAIProvider, "mock-gemini": MockAIProvider, "mock-muse": MuseResearchProvider}[name]
        result, usage = factory().analyze(task["packet"], task["mode"], settings)
        error = None
    except Exception as exc:
        result, usage, error = None, {}, type(exc).__name__
    with store.transaction(write=True) as repo:
        current = repo.get("ResearchTask", task["id"])
        metering = repo.get("TokenUsage", usage_key)
        repo.put("TokenUsage", usage_key, iso(now), {**metering, **usage, "error": error,
                 "latency_seconds": monotonic() - started}, "failed" if error else "completed")
        if current["status"] != "running" or current["started"] != task["started"]:
            return True
        if result:
            save_result(repo, result, name, now, task=task)
        else:
            state = "manual" if task["attempts"] >= settings.research_retries else "queued"
            repo.put("ResearchTask", task["id"], task["at"], {**task, "error": error,
                     "retry_at": iso(now + timedelta(minutes=task["attempts"]))}, state)
    return True
