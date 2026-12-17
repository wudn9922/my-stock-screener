"""Optional free-only public research; URL/title metadata is never evidence."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import unquote, urljoin, urlsplit

from lxml import etree, html

from scripts.conservative_pe_research_quota import SCHEDULED_CREDIT_LIMITS, RepositoryQuota, ReservationUnavailable
from scripts.conservative_pe_research_transport import AGENT, PinnedHttps, ResearchUnavailable, public_url

CONFIG = Path(__file__).resolve().parents[1] / "config/conservative-pe-research.json"
MAX_CHARS = 3000
MAX_SEARCHES = 3
MAX_ARTICLES = 6
MAX_AGE_DAYS = 30
TIMEOUT = 10
TAVILY_MONTHLY = 1000
HTML_ENCODINGS = {"utf-8", "utf8", "big5", "big5-hkscs", "gbk", "gb18030", "windows-1252", "iso-8859-1"}
USER_AGENT = AGENT.lower()
REDIRECTS = {301, 302, 303, 307, 308}
NO_REUSE = re.compile(r"\b(?:noarchive|nosnippet|noai|noindex|none)\b", re.I)
PAYWALL = re.compile(r"paywall|subscriber-only|premium-only|subscription-required|login-required", re.I)
PAYWALL_COPY = re.compile(r"\b(?:subscribe|sign in) to (?:read|continue)|subscriber exclusiv|"
                          r"訂閱後(?:才能)?閱讀|登入後繼續閱讀|僅限訂閱會員", re.I)
TAVILY_KEY = re.compile(r"tvly-[A-Za-z0-9_-]{12,180}")


def _text(value, cap):
    return " ".join(value.split())[:cap] if isinstance(value, str) else ""


def _path(link):
    url = urlsplit(link)
    return (url.path or "/") + ("?" + url.query if url.query else "")


def allowed_by_robots(raw: bytes, url: str) -> bool:
    # Conservative REP: honor all applicable Disallow directives, including
    # '*' and '$'; an Allow exception may grant less than we can prove, never more.
    agents = []
    records = False
    candidates = set()
    target = _path(url)
    for line in raw.decode("utf-8-sig", errors="strict").splitlines():
        key, sep, value = line.split("#", 1)[0].partition(":")
        if not sep:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if records:
                agents, records = [], False
            agents.append(value.lower())
            continue
        if key not in {"allow", "disallow", "crawl-delay"}:
            continue
        records = True
        if not any(agent == "*" or agent and USER_AGENT.startswith(agent) for agent in agents):
            continue
        if key == "crawl-delay":
            return False
        if key == "disallow" and value:
            if not value.startswith("/") or len(value) > 512:
                return False
            candidates.update((value, unquote(value)))
    for rule in candidates:
        anchored = rule.endswith("$")
        raw_rule = rule[:-1] if anchored else rule
        pattern = "^" + ".*".join(re.escape(part) for part in raw_rule.split("*")) + ("$" if anchored else "")
        if any(re.match(pattern, path) for path in (target, unquote(target))):
            return False
    return True


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T[0-9:+.\-]+Z?)?", value):
        return None
    try:
        if "T" in value:
            stamp = dt.datetime.fromisoformat(value)
            return (stamp.date(), stamp) if stamp.tzinfo else None
        return dt.date.fromisoformat(value), None
    except ValueError:
        return None


def _hidden(element):
    for node in (element, *element.iterancestors()):
        if (node.tag in {"script", "style", "aside", "form", "noscript", "template", "nav", "dialog"}
                or "hidden" in node.attrib or node.get("aria-hidden", "").lower() == "true"
                or re.search(r"(display\s*:\s*none|visibility\s*:\s*hidden)", node.get("style", ""), re.I)):
            return True
    return False


def _structured(root):
    for tag in root.xpath("//script[@type='application/ld+json']"):
        try:
            stack = [json.loads(tag.text or "")]
        except ValueError:
            continue
        # Never follow JSON-LD URLs, remote contexts, or references.
        for _ in range(100):
            if not stack:
                break
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                yield item
                stack.append(item.get("@graph"))


def _visible_text(element):
    parts = [element.text or ""]
    for child in element:
        if not _hidden(child):
            parts.append(_visible_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _article_schema(value):
    article_types = {"Article", "NewsArticle", "Report", "PressRelease"}
    return any(isinstance(word, str) and word in article_types for word in (value if isinstance(value, list) else [value]))


def article_evidence(reply, link, current, kind):
    content_type = reply.headers.get("content-type", "").lower()
    if (reply.status != 200 or content_type.split(";", 1)[0].strip() != "text/html"
            or NO_REUSE.search(reply.headers.get("x-robots-tag", ""))):
        raise ResearchUnavailable("unavailable or restricted article")
    charset = re.search(r";\s*charset\s*=\s*[\"']?([a-z0-9._-]+)", content_type)
    if charset and charset[1] not in HTML_ENCODINGS:
        raise ResearchUnavailable("unverified publisher character encoding")
    root = html.fromstring(reply.data, parser=html.HTMLParser(
        no_network=True, remove_comments=True, encoding=charset[1] if charset else None,
    ))
    for element in root.xpath("//meta[@name] | //*[@class or @id or @data-paywall]"):
        if ((element.get("name", "").lower() in {"robots", USER_AGENT}
                and NO_REUSE.search(element.get("content", "")))
                or element.get("data-paywall", "").lower() in {"true", "enabled", "active"}
                or PAYWALL.search(element.get("class", "") + " " + element.get("id", ""))):
            raise ResearchUnavailable("restricted publisher content")
    if any(item.get("isAccessibleForFree") is False
           or str(item.get("isAccessibleForFree")).strip().lower() in {"false", "0"}
           for item in _structured(root)):
        raise ResearchUnavailable("publisher marks this article as paid")
    articles = [node for node in root.xpath("//article") if not _hidden(node)]
    if len(articles) != 1:
        raise ResearchUnavailable("no unique visible article")
    article, = articles
    dates = root.xpath("//meta[@property='article:published_time' or @itemprop='datePublished']/@content")
    dates += article.xpath(".//time[@itemprop='datePublished']/@datetime")
    dates += [item["datePublished"] for item in _structured(root)
              if _article_schema(item.get("@type")) and "datePublished" in item]
    published = [_date(value) for value in dates]
    if not published or any(value is None or value[1] is not None and value[1] > current for value in published):
        raise ResearchUnavailable("unverified article publication date")
    known_dates = {value[0] for value in published}
    if len(known_dates) != 1:
        raise ResearchUnavailable("unverified article publication date")
    day, = known_dates
    if not 0 <= (current.date() - day).days <= MAX_AGE_DAYS:
        raise ResearchUnavailable("article publication outside allowed window")
    headings = [_visible_text(heading) for heading in article.xpath(".//h1") if not _hidden(heading)]
    title = _text((headings or root.xpath("//meta[@property='og:title']/@content") or [""])[0], 300)
    # Use visible paragraph DOM only. No snippets, model text, embedded
    # articleBody JSON, cached paywall bypass, or arbitrary page chrome.
    paragraphs, size = [], 0
    for paragraph in article.xpath(".//p"):
        if _hidden(paragraph):
            continue
        text = " ".join(_visible_text(paragraph).split())
        if text and size + len(text) + 1 <= MAX_CHARS:
            paragraphs.append(text)
            size += len(text) + 1
    body = "\n".join(paragraphs)
    if not title or len(body) < 40 or PAYWALL_COPY.search(title + "\n" + body):
        raise ResearchUnavailable("no verifiable article body")
    return {"url": link, "title": title, "date": day.isoformat(), "body": body, "kind": kind}


def read_article(transport, roots, url, current, *, clock=time.monotonic):
    deadline = clock() + TIMEOUT
    visited = set()
    for _ in range(3):
        link = public_url(url)
        host = urlsplit(link).hostname
        kind = roots.get(host)
        if kind not in {"article", "official-filing"} or link in visited:
            raise ResearchUnavailable("unreviewed publisher or redirect")
        visited.add(link)
        robots = transport.get(f"https://{host}/robots.txt", deadline=deadline)
        if robots.status == 200:
            if not allowed_by_robots(robots.data, link):
                raise ResearchUnavailable("publisher robots policy rejects reading")
        elif robots.status not in {404, 410}:
            raise ResearchUnavailable("publisher robots policy unavailable")
        reply = transport.get(link, deadline=deadline)
        if reply.status in REDIRECTS:
            location = reply.headers.get("location")
            if not location:
                raise ResearchUnavailable("ambiguous publisher redirect")
            url = urljoin(link, location)
            continue
        return article_evidence(reply, link, current, kind)
    raise ResearchUnavailable("too many publisher redirects")


def tavily_hard_stop(report):
    """Positive live machine proof, not a known key, owner hint, or response price."""
    if not isinstance(report, dict) or not isinstance(report.get("key"), dict) or not isinstance(report.get("account"), dict):
        return False
    key, account = report["key"], report["account"]
    ints = [key.get("usage"), key.get("limit"), account.get("plan_usage"), account.get("plan_limit"),
            account.get("paygo_usage"), account.get("paygo_limit")]
    if not all(type(value) is int for value in ints):
        return False
    used, key_limit, total, plan, paid_used, paid_limit = ints
    # The public usage API does not currently promise paygo_enabled; lack of
    # this explicit authoritative positive proof means no POST, even on a
    # Researcher account with numeric paygo fields showing zero.
    return (account.get("current_plan") == "Researcher" and account.get("paygo_enabled") is False
            and paid_used == paid_limit == 0 and plan == TAVILY_MONTHLY
            and 0 <= used < key_limit <= SCHEDULED_CREDIT_LIMITS[1] and used <= total < plan)


class ResearchSession:
    def __init__(self, policy, *, repository=None, tavily_key=None, transport=None, clock=time.monotonic,
                 utc_now=lambda: dt.datetime.now(dt.timezone.utc)):
        self.policy, self.key, self.clock = policy, tavily_key, clock
        self.utc_now = utc_now
        self.transport = transport if transport is not None else PinnedHttps(clock=clock)
        self.ledger = RepositoryQuota(repository) if repository is not None else None
        self.tavily_halted = False

    @classmethod
    def from_repository(cls, repository, *, tavily_key=None):
        # Config alone grants no paid permission. RepositoryQuota independently
        # requires the existing protected owner's persistent budget branch.
        policy = json.loads(CONFIG.read_bytes())
        if (not isinstance(policy, dict) or type(policy.get("version")) is not int or policy["version"] != 1
                or not all(isinstance(policy.get(key), dict) for key in ("direct", "tavily"))):
            raise ResearchUnavailable("invalid research configuration")
        return cls(policy, repository=repository, tavily_key=tavily_key)

    def search(self, query, _current):
        config = self.policy.get("tavily", {})
        if (not isinstance(config, dict) or config.get("enabled") is not True
                or self.tavily_halted or self.ledger is None
                or not isinstance(self.key, str) or not TAVILY_KEY.fullmatch(self.key)):
            return []
        if not isinstance(query, str) or not query.strip() or len(query) > 250:
            return []
        daily, rolling = config.get("dailyCredits"), config.get("rolling31Credits")
        if (type(daily) is not int or not 0 < daily <= SCHEDULED_CREDIT_LIMITS[0]
                or type(rolling) is not int or not 0 < rolling <= SCHEDULED_CREDIT_LIMITS[1]):
            return []
        deadline = self.clock() + TIMEOUT
        try:
            usage = self.transport.get("https://api.tavily.com/usage", token=self.key, deadline=deadline)
            if usage.status != 200 or not tavily_hard_stop(json.loads(usage.data)):
                raise ResearchUnavailable("unable to prove capped Tavily free routing")
            booked = self.utc_now()
            if booked.utcoffset() is None:
                raise ResearchUnavailable("unverified research quota clock")
            booked = booked.astimezone(dt.timezone.utc)
            self.ledger.reserve(booked, daily, rolling)
            sending = self.utc_now()
            if sending.utcoffset() is None:
                raise ResearchUnavailable("unverified research quota clock")
            sending = sending.astimezone(dt.timezone.utc)
            if (sending < booked or sending.date() != booked.date()
                    or (sending + dt.timedelta(seconds=TIMEOUT)).date() != booked.date()):
                raise ResearchUnavailable("research date changed before provider send")
            result = self.transport.get("https://api.tavily.com/search", token=self.key, deadline=deadline, payload={
                "query": query, "search_depth": "basic", "auto_parameters": False,
                "include_answer": False, "include_raw_content": False, "include_images": False,
                "include_usage": True, "max_results": MAX_ARTICLES,
            })
            if result.status != 200:
                raise ResearchUnavailable("Tavily did not complete")
            data = json.loads(result.data)
            credits = data.get("usage", {}).get("credits")
            if type(credits) is not int or credits != 1 or not isinstance(data.get("results"), list):
                raise ResearchUnavailable("unexpected Tavily response")
            # Candidate URLs only. Never treat vendor-supplied dates or content
            # as evidence even if the endpoint claims that it retrieved them.
            return [row["url"] for row in data["results"][:MAX_ARTICLES]
                    if isinstance(row, dict) and isinstance(row.get("url"), str)]
        except (ResearchUnavailable, ReservationUnavailable, ValueError, TypeError, AttributeError):
            self.tavily_halted = True
            return []

    def read(self, url, current):
        config = self.policy.get("direct", {})
        if not isinstance(config, dict):
            return None
        origins = config.get("origins")
        if config.get("enabled") is not True or not isinstance(origins, dict):
            return None
        try:
            return read_article(self.transport, origins, url, current, clock=self.clock)
        except (ResearchUnavailable, OSError, ValueError, LookupError, TypeError, etree.LxmlError):
            return None


def research(public, news, current, *, session=None):
    """Return verified publisher text/date only; caller can retain RSS title rows."""
    if session is None or current.utcoffset() is None:
        return []
    symbol = _text(public.get("symbol"), 28)
    issuer = _text(public.get("companyName"), 100)
    if not symbol or not issuer:
        return []
    queries = [f"{issuer} {symbol} {term}" for term in
               (("財報 營收", "法說 展望", "企業公告") if public.get("market") == "TW"
                else ("earnings revenue", "guidance results", "investor release"))]
    direct = session.policy.get("direct", {})
    if not isinstance(direct, dict) or direct.get("enabled") is not True:
        return []
    roots = direct.get("origins")
    if not isinstance(roots, dict) or not roots:
        return []
    seen, fetched, rows = set(), 0, {}

    def read_candidates(candidates):
        nonlocal fetched
        for raw in candidates:
            if fetched >= MAX_ARTICLES:
                return
            try:
                link = public_url(raw)
            except ResearchUnavailable:
                continue
            if link in seen or urlsplit(link).hostname not in roots:
                continue
            seen.add(link)
            fetched += 1
            if article := session.read(link, current):
                rows.setdefault(article["url"], article)

    # Read permitted sources first. Do not spend search credits when the
    # caller already supplied as many publicly readable links as we can use.
    read_candidates(row.get("url") for row in news[:MAX_ARTICLES] if isinstance(row, dict))
    for query in queries[:MAX_SEARCHES]:
        if fetched >= MAX_ARTICLES:
            break
        read_candidates(session.search(query, current))
    return list(rows.values())


@lru_cache(maxsize=1)
def repository_session(repository):
    """One session per run; disabled reviewed configuration performs no I/O beyond config."""
    session = ResearchSession.from_repository(repository)
    if session.policy["tavily"].get("enabled") is True:
        session.key = os.environ.get("TAVILY_API_KEY")
    return session


def research_for_repository(public, news, current, *, repository):
    """Explicit repository configuration still cannot establish paid/add-on eligibility."""
    return research(public, news, current, session=repository_session(repository))
