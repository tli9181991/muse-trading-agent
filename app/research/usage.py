from datetime import datetime

from app.services.clock import NY


def nullable_total(rows, field):
    values = [row[field] for row in rows if row.get(field) is not None]
    return sum(values) if values else None


def summarize(records, tasks, now, settings):
    grouped = {}
    for record in records:
        grouped.setdefault((record["provider"], record.get("model") or "unknown"), []).append(record)
    summary = []
    for (provider, model), rows in sorted(grouped.items()):
        latencies = [row["latency_seconds"] for row in rows if row.get("latency_seconds") is not None]
        summary.append({"provider": provider, "model": model, "requests": len(rows),
                        "failures": sum(row["status"] == "failed" for row in rows),
                        "input_tokens": nullable_total(rows, "input_tokens"),
                        "output_tokens": nullable_total(rows, "output_tokens"),
                        "reported_total_tokens": nullable_total(rows, "total_tokens"),
                        "estimated_cost": nullable_total(rows, "estimated_cost"),
                        "actual_cost": nullable_total(rows, "actual_cost"),
                        "average_latency_seconds": sum(latencies) / len(latencies) if latencies else None})
    today = now.astimezone(NY).date()
    todays_tasks = [task for task in tasks if datetime.fromisoformat(task["at"]).astimezone(NY).date() == today]
    todays_records = [record for record in records
                      if datetime.fromisoformat(record["at"]).astimezone(NY).date() == today]
    accepted = sum(task["status"] == "completed" for task in todays_tasks)
    cost = nullable_total(todays_records, "estimated_cost")
    return {"by_provider_model": summary, "daily": {
        "deep_tasks": sum(task["mode"] == "deep" for task in todays_tasks),
        "routine_deep_limit": settings.max_deep_research_tasks_per_day,
        "emergency_reserve": settings.emergency_reserve,
        "accepted_task_results": accepted, "estimated_cost": cost, "daily_cost_limit": settings.daily_cost_budget,
        "actual_cost": nullable_total(todays_records, "actual_cost"),
        "estimated_cost_per_accepted_task": cost / accepted if cost is not None and accepted else None}}
