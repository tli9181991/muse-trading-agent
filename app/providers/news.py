from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx
from pydantic import ValidationError

from app.config import env
from app.schemas import Article
from app.services.clock import iso


def normalized(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def digest(text):
    return sha256(text.encode()).hexdigest()[:24]


def canonical(value):
    if not value:
        return ""
    url = urlsplit(str(value))
    query = urlencode(sorted((k, v) for k, v in parse_qsl(url.query)
                             if not k.lower().startswith("utm_") and k not in {"fbclid", "gclid"}))
    return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path.rstrip("/"), query, ""))


class NewsProvider(ABC):
    @abstractmethod
    def collect(self, since, now):
        pass


class MockNewsProvider(NewsProvider):
    def __init__(self, scenario):
        self.scenario = scenario

    def collect(self, since, now):
        if self.scenario not in {"breaking", "duplicate", "budget", "classification", "connector"}:
            return []
        minute = now.replace(second=0, microsecond=0)
        is_major = self.scenario != "classification"
        article = Article(title="SIMULATED: NVDA guidance surprise" if is_major else
                          "SIMULATED: NVDA analyst update",
                          summary="Synthetic market event for workflow testing.",
                          published_at=minute, source="Simulation", associated_tickers=["NVDA"],
                          category="guidance" if is_major else "analyst", simulated=True)
        return [article, article] if self.scenario == "duplicate" else [article]


class RSSNewsProvider(NewsProvider):
    def __init__(self, urls):
        if not urls:
            raise ValueError("RSS_URLS must contain at least one feed")
        self.urls = urls

    def collect(self, since, now):
        articles = []
        with httpx.Client(timeout=6, follow_redirects=True) as client:
            for url in self.urls:
                response = client.get(url)
                response.raise_for_status()
                root = ElementTree.fromstring(response.content)
                for item in root.findall(".//item") + root.findall(".//{*}entry"):
                    title = item.findtext("{*}title")
                    pub = item.findtext("{*}pubDate") or item.findtext("{*}published") or item.findtext("{*}updated")
                    link = item.find("{*}link")
                    if not title or not pub or link is None:
                        continue
                    try:
                        try:
                            date = parsedate_to_datetime(pub)
                        except ValueError:
                            date = datetime.fromisoformat(pub)
                        article = Article(title=title, summary=item.findtext("{*}description") or
                                          item.findtext("{*}summary") or "", source=url,
                                          source_url=link.get("href") or link.text, published_at=date)
                        if since <= article.published_at <= now:
                            articles.append(article)
                    except (ValueError, TypeError):
                        continue
        return articles


class HTTPNewsProvider(NewsProvider):
    """Adapter for an authorized endpoint returning an articles array in the Article schema."""

    def __init__(self, url, key, search=False):
        if not url or not key:
            raise ValueError("Set NEWS_API_URL and NEWS_API_KEY")
        self.url, self.key, self.search = url, key, search

    def collect(self, since, now):
        params = {"since": iso(since), "until": iso(now)}
        if self.search:
            params["q"] = "US equities market earnings guidance regulation"
        response = httpx.get(self.url, params=params, headers={"Authorization": f"Bearer {self.key}"}, timeout=8)
        response.raise_for_status()
        articles = []
        for item in response.json()["articles"]:
            try:
                article = Article.model_validate(item)
            except ValidationError:
                continue
            if since <= article.published_at <= now:
                articles.append(article)
        return articles


def news_provider(scenario):
    if env.news_provider == "rss":
        return RSSNewsProvider(env.rss_urls.split())
    if env.news_provider in {"api", "search"}:
        return HTTPNewsProvider(env.news_api_url, env.news_api_key, env.news_provider == "search")
    return MockNewsProvider(scenario if env.app_mode == "demo" else "normal")


def ingest(repo, articles, now, settings):
    old = repo.list("NewsArticle", limit=None)
    urls = {(a["canonical_url"], normalized(a["summary"])) for a in old if a["canonical_url"] and a["summary"]}
    titles = {(a["normalized_title"], a["content_hash"]) for a in old}
    hashes = {a["content_hash"] for a in old}
    recent = repo.list("MarketEvent", limit=150)
    changed = {}
    duplicates = 0
    for article in articles:
        data = article.model_dump(mode="json")
        url = canonical(article.source_url)
        title = normalized(article.title)
        content_hash = digest(title + "|" + normalized(article.summary))
        url_match = bool(url and article.summary and (url, normalized(article.summary)) in urls)
        if content_hash in hashes or (title, content_hash) in titles or url_match:
            duplicates += 1
            continue
        ticker_mentions = re.findall(r"\$([A-Z]{1,6})\b", article.title)
        data["associated_tickers"] = sorted(set(article.associated_tickers + ticker_mentions))
        data.update(canonical_url=url, normalized_title=title, content_hash=content_hash,
                    collected_at=iso(now), processing_status="clustered", article_id=content_hash)
        repo.put("NewsArticle", content_hash, iso(now), data)
        if url and article.summary:
            urls.add((url, normalized(article.summary)))
        titles.add((title, content_hash))
        hashes.add(content_hash)

        category = article.category
        if category == "general":
            for pattern, label in ((r"guidance (cut|raised)|raises guidance|cuts guidance", "guidance"),
                                   (r"earnings (beat|miss|surprise)|beats estimates|misses estimates", "earnings"),
                                   (r"fda approval|sec charges|antitrust ruling", "regulatory"),
                                   (r"unexpected rate (cut|hike)|emergency rate", "macro")):
                if re.search(pattern, title):
                    category = label
                    break
        material = category in {"guidance", "earnings", "regulatory", "policy", "macro"}
        tags = set(data["associated_tickers"])
        words = set(title.split())
        event = next((e for e in [*changed.values(), *recent]
                      if e.get("kind") == "news" and
                      now - datetime.fromisoformat(e["at"]) <= timedelta(hours=20) and
                      (bool(url and url in e.get("urls", [])) or
                       (tags.intersection(e["tickers"]) and
                        (material and category == e["category"] or
                         len(words.intersection(e["words"])) / max(1, len(words.union(e["words"]))) >= .55)))), None)
        key = event["id"] if event else digest(content_hash + "news")
        ids = [*event["article_ids"], content_hash] if event else [content_hash]
        updated = {"kind": "news", "title": article.title, "category": category,
                   "tickers": sorted(tags.union(event["tickers"] if event else [])),
                   "article_ids": ids, "urls": list(dict.fromkeys([*(event.get("urls", []) if event else []), url])),
                   "words": sorted(words), "material": material or bool(event and event["material"]),
                   "version": len(ids), "simulated": article.simulated}
        from app.research.router import priority
        updated["score"] = priority(settings, novelty=1 if not event else .55,
                                    materiality=1 if updated["material"] else .43,
                                    confirmation=0, relevance=.65 if tags else .3,
                                    credibility=.65 if article.simulated else .55,
                                    override=updated["material"])
        changed[key] = repo.put("MarketEvent", key, iso(now), updated)
        repo.put("EventArticleMapping", f"{key}:{content_hash}", iso(now),
                 {"event_id": key, "article_id": content_hash})
    return list(changed.values()), duplicates
