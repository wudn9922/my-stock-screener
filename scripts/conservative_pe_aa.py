"""Daily model ranking from Artificial Analysis (https://artificialanalysis.ai/).

Reads the free language-model list (one key, a few GETs per run) and maps the
Intelligence Index onto the configured providers, onto the model recorded in
an existing report, and onto zero-price ":free" models listed by OpenRouter.
Without ARTIFICIAL_ANALYSIS_API_KEY nothing is fetched and nothing is ranked.

Matching never guesses upward: a model id is compared by its normalized name
(``qwen/qwen3.8-27b`` -> ``qwen3-8-27b``); when AA lists several effort
variants, only the level actually requested (or a genuinely unqualified model) matches.
config/conservative-pe-aa-models.json can pin a model id to an exact AA slug.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re

import requests

ROOT = Path(__file__).resolve().parents[1]
AA_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
OVERRIDES = ROOT / "config/conservative-pe-aa-models.json"
MAX_PAGES = 8
MIN_GAIN = 3.0  # Index points a new model must add before an existing report is replaced.
SNAPSHOT_PENALTY = 5.0  # Owner rule: a report scored from the dated snapshot (old index) counts 5 points lower.
ATTRIBUTION = "Model scores: Artificial Analysis Intelligence Index (https://artificialanalysis.ai/)"
EFFORT_WORDS = {"minimal", "low", "medium", "high", "xhigh", "max", "reasoning", "non-reasoning",
                "thinking", "non-thinking", "adaptive", "persistent"}
# modelEffort of a report whose provider sent no reasoning level (the provider default was never
# verified). Such a report never borrows an AA score for its model.
UNVERIFIED_EFFORT = "provider-default-unverified"
DATE_SUFFIX = re.compile(r"-(?:20[0-9]{6}|[0-9]{4}-[0-9]{2}-[0-9]{2})$")


class Unavailable(Exception):
    """Fixed labels only; never echo a response body or the key."""


def normalize(value):
    text = str(value or "").strip().lower()
    text = text.removesuffix(":free").removesuffix("-free")
    text = text.rsplit("/", 1)[-1]
    text = re.sub(r"[._\s]+", "-", text)
    text = DATE_SUFFIX.sub("", text)
    return re.sub(r"-+", "-", text).strip("-")


# Numeric release tags (MMDD, YYMMDD, YYYYMMDD / YYYY-MM-DD) are identities, not effort labels.
RELEASE = re.compile(r"(?:^|[-_.\s])((?:20\d{2}-?\d{2}-?\d{2}|\d{6}|\d{4}))$")
EFFORT_ORDER = ("max", "xhigh", "high", "medium", "low", "minimal", "none")


# These four forms of this particular release are already verified by the 1214 receipt.
# Do not shorten dates on other models/years to an ambiguous month and day.
KNOWN_1214_SPELLING = re.compile(
    r"(deepseek[-_.\s]v4[-_.]1[-_.\s]flash[-_.\s])(?:261214|20261214|2026-12-14)(?=$|[-_.\s:(])", re.I)


def release_label(label):
    return KNOWN_1214_SPELLING.sub(r"\g<1>1214", str(label or ""))


def release_tag(label):
    text = release_label(label).lower().rsplit("/", 1)[-1].removesuffix(":free").removesuffix("-free")
    text = re.sub(r"\s*\([^()]*\)$", "", text).strip()
    if text.rsplit("-", 1)[-1] in EFFORT_WORDS:
        text = text.rsplit("-", 1)[0]
    match = RELEASE.search(text)
    if not match:
        return None
    digits = match[1].replace("-", "")
    return digits if 1 <= int(digits[-4:-2]) <= 12 and 1 <= int(digits[-2:]) <= 31 else None


def split_name(name):
    """'GLM-5.3 (Max)' -> ('glm-5-3', 'max')."""
    match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", str(name or ""))
    if not match:
        return normalize(name), None
    return normalize(match.group(1)), normalize(match.group(2)) or None


@dataclass(frozen=True)
class Entry:
    slug: str
    name: str
    base: str
    effort: str | None
    score: float


@dataclass
class Ranking:
    version: str = ""
    entries: tuple = ()
    overrides: dict = field(default_factory=dict)
    status: str = "no-key"

    def __bool__(self):
        return bool(self.entries)

    def lookup(self, model, effort=None):
        """Return the matching Entry or None. Never the higher of two guesses."""
        if not self.entries or not model:
            return None
        wanted = normalize(effort) if effort else None
        pinned = self.overrides.get(str(model)) or self.overrides.get(normalize(model))
        if pinned:
            entry = next((e for e in self.entries if e.slug == pinned), None)
            return entry if entry and entry.effort in (None, wanted) else None
        key = normalize(release_label(model))
        if not key:
            return None
        revision = release_tag(model)
        matches = []
        for entry in self.entries:
            slug = normalize(release_label(entry.slug))
            base, _ = split_name(release_label(entry.name))
            # A generic catalog slug can point at a named release (e.g. 1214 Max). Even an
            # exact slug match cannot identify that release on an unversioned provider route.
            if any(tag and tag != revision for tag in (release_tag(entry.name), release_tag(entry.slug))):
                continue
            if (base == key or normalize(release_label(entry.base)) == key or slug == key
                    or slug.startswith(key + "-") and slug[len(key) + 1:] in EFFORT_WORDS):
                matches.append(entry)
        # Some AA rows specify effort only in the slug. Never let Max satisfy High or a
        # request with no effort. An unqualified row is still a usable model-wide rating.
        def rated_effort(entry):
            suffix = normalize(release_label(entry.slug)).removeprefix(key + "-")
            return entry.effort or (suffix if suffix in EFFORT_WORDS else None)

        exact = [e for e in matches if rated_effort(e) == wanted]
        plain = [e for e in matches if rated_effort(e) is None]
        return min(exact or plain, key=lambda e: e.score, default=None)

    def score(self, model, effort=None):
        entry = self.lookup(model, effort)
        return entry.score if entry else None


def provider_effort(row):
    return row.get("reasoning_effort") or (row.get("thinking_level") or "").lower() or None


def load_overrides(path=OVERRIDES):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise ValueError("Invalid AA model overrides")
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def parse_entries(items):
    entries = []
    for item in items:
        if not isinstance(item, dict):
            continue
        evaluations = item.get("evaluations") if isinstance(item.get("evaluations"), dict) else {}
        score = evaluations.get("artificial_analysis_intelligence_index")
        slug, name = item.get("slug"), item.get("name")
        if (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100
                or not isinstance(slug, str) or not slug or not isinstance(name, str)):
            continue
        base, effort = split_name(name)
        entries.append(Entry(slug, name[:120], base, effort, float(score)))
    return tuple(entries)


def fetch(session, key, *, url=AA_URL, overrides=None):
    """One GET per page, at most MAX_PAGES. Free tier: 100 requests per 24 hours."""
    key = (key or "").strip()
    if not key:
        return Ranking(status="no-key")
    items, version = [], ""
    try:
        for page in range(1, MAX_PAGES + 1):
            response = session.get(url, params={"page": page}, headers={"x-api-key": key, "Accept": "application/json"},
                                   timeout=20, allow_redirects=False)
            if response.status_code != 200:
                raise Unavailable("rate-limited" if response.status_code == 429 else f"http-{response.status_code}")
            payload = response.json()
            data = payload.get("data")
            if not isinstance(data, list):
                raise Unavailable("invalid-format")
            version = str(payload.get("intelligence_index_version") or version)[:40]
            items.extend(data)
            pagination = payload.get("pagination") if isinstance(payload.get("pagination"), dict) else {}
            if pagination.get("has_more") is not True:
                break
    except Unavailable as error:
        return Ranking(status=str(error))
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        return Ranking(status="unavailable")
    entries = parse_entries(items)
    try:
        pins = load_overrides() if overrides is None else overrides
    except (OSError, ValueError):
        pins = {}
    return Ranking(version, entries, pins, "ok" if entries else "empty")


def provider_scores(ranking, rows):
    """provider id -> AA index for configured rows (unrated rows are omitted)."""
    scores = {}
    for key, row in rows.items():
        value, _ = model_score(ranking, row["model"], provider_effort(row))
        if value is not None:
            scores[key] = value
    return scores


ORCA_1214_ID = "deepseek/deepseek-v4.1-flash-1214-free"
ORCA_1214_ECHO = "deepseek-v4-1-flash-261214"
DEEPSEEK_41 = re.compile(r"^deepseek[-_.]v4[-_.]1[-_.]flash(?:$|[-_.])")
EXACT_1214_AA = re.compile(r"^deepseek[-_.\s]v4[-_.]1[-_.\s]flash[-_.\s](?:1214|261214|20261214|2026-12-14)(?:$|[-_.\s(])", re.I)


def deepseek_v41(model):
    return isinstance(model, str) and DEEPSEEK_41.match(
        model.lower().removesuffix(":free").removesuffix("-free").rsplit("/", 1)[-1]
    ) is not None


def proven_1214_report(report):
    # The upstream echo alone establishes a family for audit, not proof of effort.
    # Never substitute today's route/model configuration for a prior receipt.
    if report.get("modelEffort") not in ("low", "medium", "high", "max"):
        return False
    if report.get("provider") == "orcarouter-aa":
        return (report.get("model") in (ORCA_1214_ID, ORCA_1214_ECHO)
                and report.get("modelRevision") in ("1214", "261214", "20261214", "2026-12-14"))
    from scripts.build_conservative_pe import SANDBASE_1214_MODEL, SANDBASE_ROUTE, sandbase_model_matches

    return (report.get("provider") == SANDBASE_ROUTE and report.get("modelRevision") == "1214"
            and sandbase_model_matches(report.get("model"), SANDBASE_1214_MODEL))


def verified_1214_score(report, exact_scores):
    """Highest score from the caller's independently version-checked source, at this effort only."""
    if not proven_1214_report(report):
        return None
    return max((score for effort, score in exact_scores
                if score is not None and effort == report["modelEffort"]), default=None)


def report_score(ranking, report, rows):
    """Score of the model that wrote an existing report, or None when unknown."""
    if not isinstance(report, dict) or not known_effort(report):
        return None
    if deepseek_v41(report.get("model")):
        # Same exact-effort aggregation as the replacement planner. Never borrow Max for High.
        return verified_1214_score(report, ((entry.effort, entry.score) for entry in ranking.entries
                                            if (EXACT_1214_AA.match(entry.slug) or EXACT_1214_AA.match(entry.name))
                                            and all(release_tag(v) in (None, "1214") for v in (entry.name, entry.slug))))
    row = rows.get(report.get("provider")) if isinstance(report.get("provider"), str) else None
    model = report.get("model")
    # A different model may be selected tomorrow; never score a past report as today's route.
    if not model and row and row.get("id") in {"gemini-flash", "gemini-hydrogen", "groq-qwen", "cloudflare-qwen"}:
        model = row["model"]
    score, _ = model_score(ranking, model, report["modelEffort"])
    if score is None and report.get("provider") == "openrouter-aa":
        # The free receipt may omit “:free” or append a dated snapshot. It was checked on write.
        tested = next((key for key in TESTED_FREE if isinstance(model, str)
                       and model.split("/", 1)[0] == key.split("/", 1)[0]
                       and normalize(model) == normalize(key)), None)
        if tested:
            score, _ = model_score(ranking, tested, report["modelEffort"])
    return score


def known_effort(report):
    return report.get("modelEffort") in EFFORT_ORDER


# Self-tested, not an AA score: same 2026-12-23 rubric, Particle ~78 on 8 stocks vs DeepSeek 1214
# ~71 on 6. Owner's placement for today's Max route: two above 1214 Max, below MIN_GAIN. The
# old comparison used the model default, not an AA evaluation or a verified per-effort benchmark.
TESTED_FREE = {"particle-ai/particle-1:free": 42.0}


def model_score(ranking, model, effort):
    if not isinstance(model, str) or not model:
        return None, None
    official = ranking.score(model, effort)
    if official is not None:
        return official, "AA"
    if model in TESTED_FREE and effort == "max":
        return TESTED_FREE[model], "自測"
    return None, None


FLOOR = 40.0  # DeepSeek 1214 at max effort, for a day its own rating cannot be read.


def below_floor(ranking, rows):
    """Routes the daily run may not write with: rated below DeepSeek 1214, or not rated at all.

    On a day without the live index the dated snapshot decides, so the run keeps its best configured route."""
    floor = model_score(ranking, ORCA_1214_ID, orcarouter_effort(ORCA_1214_ID))[0]
    floor = FLOOR if floor is None else floor
    snapshot = {} if ranking else snapshot_scores()
    weak = set()
    for key, row in rows.items():
        value, source = model_score(ranking, row["model"], provider_effort(row))
        value = snapshot.get(row["model"]) if value is None else value
        # The owner placed the self-tested model above DeepSeek 1214, wherever the index moves.
        if value is None or value < floor and source != "自測":
            weak.add(key)
    return weak


def openrouter_effort(row):
    info = row.get("reasoning")
    if not isinstance(info, dict) or "supported_efforts" not in info:
        return None
    levels = info["supported_efforts"]
    if levels is None:
        return "max"
    if isinstance(levels, list):
        return next((level for level in EFFORT_ORDER if level in levels), None)
    return None


OPENROUTER_OUTPUT_CAP = 64000


def openrouter_output_cap(row):
    # A context window is not an output limit. If neither the model nor its top provider
    # publishes an output limit, don't guess one or send an oversized daily request.
    top = row.get("top_provider") if isinstance(row.get("top_provider"), dict) else {}
    values = [o[k] for o in (row, top) for k in ("max_completion_tokens", "max_output_tokens")
              if o.get(k) is not None]
    if not values or any(type(v) is not int or v <= 0 for v in values):
        return None
    contexts = [o["context_length"] for o in (row, top) if type(o.get("context_length")) is int and o["context_length"] > 0]
    return min(OPENROUTER_OUTPUT_CAP, *values, *contexts)


def orcarouter_effort(model):
    return "max" if deepseek_v41(model) else None


def openrouter_rows_by_id(catalog_rows):
    """Only unique IDs; pricing, effort and output metadata must come from the same row."""
    unique, ambiguous = {}, set()
    for row in catalog_rows:
        if isinstance(row, dict) and isinstance(model := row.get("id"), str):
            if model in unique:
                ambiguous.add(model)
            unique[model] = row
    return {model: row for model, row in unique.items() if model not in ambiguous}


def free_openrouter_models(ranking, catalog_rows):
    """Zero-price ':free' OpenRouter models that AA rates or we tested, best first: [(score, id)]."""
    picks = []
    for model, row in openrouter_rows_by_id(catalog_rows).items():
        pricing = row.get("pricing")
        if (not isinstance(model, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}/[a-z0-9][a-z0-9._-]{0,127}:free", model)
                or openrouter_output_cap(row) is None or not isinstance(pricing, dict)
                or any(str(pricing.get(k, "x")) not in ("0", "0.0") for k in ("prompt", "completion"))
                or any(str(v) not in ("0", "0.0") for k, v in pricing.items() if k not in ("discount",))):
            continue
        score, _ = model_score(ranking, model, openrouter_effort(row))
        if score is not None:
            picks.append((score, model))
    return sorted(picks, key=lambda item: (-item[0], item[1]))


ORCA_MODELS_URL = "https://api.orcarouter.ai/v1/models"


def orcarouter_catalog(session):
    """OrcaRouter's public model list (no key sent), or [] when unavailable."""
    try:
        response = session.get(ORCA_MODELS_URL, timeout=15, allow_redirects=False)
        if response.status_code != 200:
            return []
        rows = response.json().get("data")
        return rows if isinstance(rows, list) else []
    except (requests.RequestException, ValueError, AttributeError):
        return []


def zero_price(value):
    try:
        return float(str(value)) == 0
    except ValueError:
        return False


def orcarouter_free_ids(catalog_rows):
    """Zero-price '-free' model ids in OrcaRouter's catalog, rated or not."""
    ids = []
    for row in catalog_rows:
        if not isinstance(row, dict):
            continue
        model, pricing = row.get("id"), row.get("pricing")
        if (isinstance(model, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}/[a-z0-9][a-z0-9._-]{0,127}-free", model)
                and ".." not in model and isinstance(pricing, dict) and pricing
                and all(zero_price(v) for v in pricing.values()) and model not in ids):
            ids.append(model)
    return ids


def free_orcarouter_models(ranking, catalog_rows):
    """Zero-price '-free' OrcaRouter models that AA rates, best first: [(score, id)]."""
    picks = [(ranking.score(model, orcarouter_effort(model)), model) for model in orcarouter_free_ids(catalog_rows)]
    return sorted(((score, model) for score, model in picks if score is not None), key=lambda item: (-item[0], item[1]))


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_ID = re.compile(r"gemini-[a-z0-9][a-z0-9.-]{0,63}")
# Not text-generation models for this prompt (speech, pictures, embeddings, realtime, agents).
GEMINI_SKIP = re.compile(r"(?:^|-)(?:tts|image|images|embedding|embed|live|audio|native|robotics|computer|aqa|veo|imagen)(?:-|$)")


def gemini_catalog(session, key):
    """Gemini API model ids this key can call with generateContent, or [] when unavailable.

    One GET per page (at most MAX_PAGES); the key goes in the x-goog-api-key header only.
    """
    key = (key or "").strip()
    if not key:
        return []
    ids, token = [], None
    try:
        for _ in range(MAX_PAGES):
            params = {"pageSize": 1000, **({"pageToken": token} if token else {})}
            response = session.get(GEMINI_BASE + "/models", params=params, timeout=20, allow_redirects=False,
                                   headers={"x-goog-api-key": key, "Accept": "application/json"})
            if response.status_code != 200:
                return []
            payload = response.json()
            for row in payload.get("models") or ():
                if not isinstance(row, dict):
                    continue
                name = str(row.get("name") or "").removeprefix("models/")
                methods = row.get("supportedGenerationMethods")
                if (GEMINI_ID.fullmatch(name) and ".." not in name and not GEMINI_SKIP.search(name)
                        and isinstance(methods, list) and "generateContent" in methods and name not in ids):
                    ids.append(name)
            token = payload.get("nextPageToken")
            if not isinstance(token, str) or not token:
                break
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        return []
    return ids


def gemini_free(session, key, model):
    """False when this key cannot call the model now (no free-tier quota, or not permitted).

    The models list also shows paid-only models (e.g. Gemini 4 Neon/Carbon), which answer
    429 at once on a free key. One tiny generateContent call tells them apart; a 429 costs
    no quota, a 200 costs one request. Busy (5xx) or unreachable counts as usable.
    """
    try:
        response = session.post(f"{GEMINI_BASE}/models/{model}:generateContent", timeout=60,
                                allow_redirects=False,
                                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                                json={"contents": [{"role": "user", "parts": [{"text": "OK"}]}],
                                      "generationConfig": {"maxOutputTokens": 8}})
    except requests.RequestException:
        return True
    return response.status_code not in (401, 403, 404, 429)


def best_gemini_models(ranking, ids, effort="high"):
    """Gemini API models that AA rates at this effort, best first."""
    picks = [(ranking.score(model, effort), model) for model in ids]
    return sorted(((score, model) for score, model in picks if score is not None),
                  key=lambda item: (-item[0], item[1]))


SNAPSHOT = ROOT / "config/conservative-pe-aa-snapshot.json"

# Known level of the dated snapshot, not a claim about the current AA score.
# Flash was explicitly configured/ranked at LOW when its 22-point rating was saved.
# Other historical snapshot scores lack level provenance; retain their existing
# fallback behavior only for reports with a recorded effort.
SNAPSHOT_KNOWN_EFFORTS = {"gemini-3-8-flash": "low"}


def snapshot_known_effort(model):
    return SNAPSHOT_KNOWN_EFFORTS.get(normalize(model))


def snapshot_effort_agrees(model, effort):
    known = snapshot_known_effort(model)
    return known is None or known == effort


def snapshot_scores(path=SNAPSHOT):
    """Exact model id -> score from the dated AA snapshot, or {} when unreadable."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("scores")
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: float(v) for k, v in raw.items()
            if isinstance(k, str) and type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 100}


def score_label(model, score, source):
    if score is None:
        return "未評分（沒有標明版本）" if model == "deepseek-v4.1-flash" else "未評分"
    return f"{score:g}（自測）" if source == "自測" else f"{score:g}"


def summary_table(ranking, scores, rows, extra=()):
    if ranking:
        heading = (f"AA ranking: {len(ranking.entries)} models, index {ranking.version or '-'}; "
                   f"replace when the new model scores at least {MIN_GAIN:g} higher\n")
    else:
        heading = f"AA ranking: {ranking.status} (no model scores; age-based refresh only)\n"
    lines = [heading, "| Provider | Model | 分數（AA／自測） | 送出思考等級 |", "|---|---|---:|---|"]
    for key, row in rows.items():
        model, effort = row["model"], provider_effort(row)
        _, source = model_score(ranking, model, effort)
        lines.append(f"| {key} | {model} | {score_label(model, scores.get(key), source)} | {effort or '未送'} |")
    for route, score, model, effort in extra:
        _, source = model_score(ranking, model, effort)
        lines.append(f"| {route} | {model} | {score_label(model, score, source)} | {effort or '未送'} |")
    return "\n".join(lines) + f"\n\n{ATTRIBUTION}\n"


def openrouter_free_left(session, key):
    """OpenRouter GET /key free-model counter as (remaining, limit), or None."""
    try:
        response = session.get("https://openrouter.ai/api/v1/key", headers={"Authorization": "Bearer " + key},
                               timeout=10, allow_redirects=False)
        if response.status_code != 200:
            return None
        quota = response.json()["data"]["free_model_daily_requests"]
        remaining, limit = quota["remaining"], quota["limit"]
        if type(remaining) is int and type(limit) is int and 0 <= remaining <= limit:
            return remaining, limit
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


class Upgrades:
    """Callable for plan_reports: minimum AA score to replace an existing report, or None."""

    def __init__(self, ranking, rows, scores, snapshot=None):
        self.ranking, self.rows = ranking, rows
        self.best = max(scores.values(), default=None)
        self.thresholds = {}
        self.unrated = {}
        self.snapshot = snapshot_scores() if snapshot is None else snapshot
        self.from_snapshot = {}

    def fallback(self, old):
        """Dated snapshot score minus SNAPSHOT_PENALTY for the exact model id, when the live index no longer names it."""
        if not isinstance(old, dict) or not known_effort(old) or deepseek_v41(old.get("model")):
            return None
        model = old.get("model")
        if not snapshot_effort_agrees(model, old["modelEffort"]):
            return None
        value = self.snapshot.get(model) if isinstance(model, str) else None
        if value is None:
            return None
        model = str(old["model"])[:80]
        self.from_snapshot[model] = self.from_snapshot.get(model, 0) + 1
        return max(0.0, value - SNAPSHOT_PENALTY)

    def __call__(self, old):
        value = report_score(self.ranking, old, self.rows)
        if value is None:
            value = self.fallback(old)
        if value is None:
            model = str(old.get("model") or old.get("provider") or "-")[:80]
            self.unrated[model] = self.unrated.get(model, 0) + 1
            return None
        need = value + MIN_GAIN
        return need if self.best is not None and self.best >= need else None
