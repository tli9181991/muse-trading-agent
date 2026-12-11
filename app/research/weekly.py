from datetime import datetime, timedelta

from app.research.evaluation import trade_metrics
from app.services.clock import iso


def review(repo, now):
    since = now - timedelta(days=7)

    def recent(rows):
        return [row for row in rows if since <= datetime.fromisoformat(row["at"]) <= now]

    evaluations = recent(repo.list("AlphaEvaluation", limit=None))
    usage = recent(repo.list("TokenUsage", limit=None))
    reports = recent(repo.list("ResearchReport", limit=None))
    fills = recent(repo.list("Fill", limit=None))
    signals = recent(repo.list("StrategySignal", limit=None))
    providers = sorted({item["provider"] for item in [*reports, *evaluations, *usage]})
    summaries = []
    for name in providers:
        matches = [item for item in evaluations if item["provider"] == name]
        accepted = [item for item in reports if item["provider"] == name]
        costs = [item["estimated_cost"] for item in usage
                 if item["provider"] == name and item.get("estimated_cost") is not None]
        positive = [item for item in matches if item["benchmark_relative"] > 0]
        summaries.append({"provider": name, "evaluated_candidates": len(matches), "outperformed": len(positive),
                          "reports": len(accepted), "reports_with_sources": sum(bool(item["sources"]) for item in accepted),
                          "estimated_cost": sum(costs) if costs else None,
                          "cost_per_outperforming_candidate": sum(costs) / len(positive) if costs and positive else None})
    return {"from": iso(since), "through": iso(now), "provider_summary": summaries,
            "positive_observations": [item for item in evaluations if item["benchmark_relative"] > 0],
            "negative_observations": [item for item in evaluations if item["benchmark_relative"] < 0],
            "new_themes": recent(repo.list("ThemeStockMapping", limit=None)),
            "risk_rejections": [item for item in signals if item["status"] == "rejected"],
            "paper_results": trade_metrics(fills)}
