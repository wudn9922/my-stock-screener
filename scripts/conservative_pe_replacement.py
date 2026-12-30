"""One replacement policy for every conservative-PE fill route (ember, hourly free fill).

Missing reports always come first (stocks with filing segments first, then by symbol).
An existing report is then a replacement candidate when
  (a) the score of the model that wrote it is known and strictly below the route's own
      score ("lower-score"), or
  (b) it is at least STALE_DAYS old ("stale"), whatever its score.
Candidates are mixed into one queue by
    priority = max(0, route score - report score) + AGE_WEIGHT * age in days
(an unknown score on either side adds no gap), highest first; ties: older first, then symbol.
Never replaced: symlinks, unreadable or non-regular files, and a report the same route's
model wrote less than STALE_DAYS ago.

Every route shares one ranking: the route registry config/conservative-pe-routes.json lists
each route's model, reasoning levels (highest first) and the score at each level. A route runs
at its first level; its score is that level's score. A report's score is the registry level
matching its model and recorded modelEffort. Unlisted models with a recorded effort may use
the dated AA snapshot config/conservative-pe-aa-snapshot.json. A known historical
snapshot effort can also match a superseded registry level; an explicitly unscored
registry level or a missing/unverified effort stays unknown. A route therefore never replaces a
report written by an equal or higher-scored route within STALE_DAYS. Missing reports are open
to every route (no route waits for a higher-ranked one).
"""
from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import json

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_aa as aa

SNAPSHOT = pe.ROOT / "config/conservative-pe-aa-snapshot.json"
REGISTRY = pe.ROOT / "config/conservative-pe-routes.json"
STALE_DAYS = 25  # Owner's choice (2026-12-16): replace reports not refreshed for 25 days.
# Owner's choice (2026-12-16): mix score gap and age. 0.4 points a day makes a 25-day-old
# report weigh the same as a 10-point score gap.
AGE_WEIGHT = 0.4
ORCA_1214_MIN_SCORE_GAP = 3  # Applies only to score-based replacements on the exact 1214 alias.
KINDS = ("missing", "lower-score", "stale")
LABELS = {"missing": ("Missing", "filled", "still missing"),
          "lower-score": ("Lower score", "replaced", "still lower score"),
          "stale": (f"Stale (>= {STALE_DAYS} days)", "replaced", "still stale")}
UNVERIFIED_EFFORT = aa.UNVERIFIED_EFFORT


@dataclass(frozen=True)
class Snapshot:
    as_of: str
    scores: dict  # model id -> AA index (as listed, effort not given)


@dataclass(frozen=True)
class Level:
    effort: str
    score: float | None


@dataclass(frozen=True)
class Entry:
    """One registry route."""
    id: str
    workflow: str
    provider: str
    model: str
    levels: tuple
    fixed_level: bool
    reasoning_param: str | None
    daily_cap: int
    ledger: str | None
    free_until: str | None
    time_limited_free: bool
    version: str | None = None  # Provider-stated model version when the id does not carry it.

    @property
    def score(self):
        return self.levels[0].score


@dataclass(frozen=True)
class Book:
    """Everything a ranking needs: the registry and the AA snapshot."""
    as_of: str
    routes: dict  # id -> Entry, in file order
    snapshot: Snapshot


@dataclass(frozen=True)
class Route:
    """A route at one level: the model it sends, the effort it actually sends, that level's score."""
    name: str
    model: str
    effort: str | None
    score: float | None
    provider: str | None = None  # Set only when no other route writes this provider id.


ROUTE_FIELDS = {"id", "workflow", "provider", "model", "levels", "fixedLevel", "reasoningParam", "dailyCap", "ledger",
                "freeUntil", "timeLimitedFree"}
OPTIONAL_FIELDS = {"version"}


def _score(value):
    return type(value) in (int, float) and 0 <= value <= 100


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def load_snapshot(path=SNAPSHOT):
    """Snapshot from the dated file; raises pe.Invalid when malformed."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        as_of, source, scores = raw["asOf"], raw["source"], raw["scores"]
    except (OSError, ValueError, KeyError, TypeError):
        raise pe.Invalid("Invalid AA snapshot") from None
    if (not isinstance(as_of, str) or not pe.date(as_of) or not _text(source)
            or not isinstance(scores, dict) or not scores
            or not all(isinstance(k, str) and k and _score(v) for k, v in scores.items())):
        raise pe.Invalid("Invalid AA snapshot")
    return Snapshot(as_of, dict(scores))


def _entry(row):
    if not isinstance(row, dict) or not ROUTE_FIELDS <= set(row) <= ROUTE_FIELDS | OPTIONAL_FIELDS:
        raise ValueError
    levels = row["levels"]
    if (not all(_text(row[k]) for k in ("id", "workflow", "provider", "model"))
            or not isinstance(levels, list) or not levels
            or not all(isinstance(v, dict) and set(v) == {"effort", "score"} and _text(v["effort"])
                       and v["effort"] == v["effort"].strip().lower() and (v["score"] is None or _score(v["score"]))
                       for v in levels)
            or len({v["effort"] for v in levels}) != len(levels)
            or type(row["fixedLevel"]) is not bool or type(row["timeLimitedFree"]) is not bool
            or (row["fixedLevel"] and len(levels) != 1)
            or not (row["reasoningParam"] is None or _text(row["reasoningParam"]))
            or (row["reasoningParam"] is None and len(levels) != 1)
            or type(row["dailyCap"]) is not int or not 1 <= row["dailyCap"] <= 1000
            or not (row["ledger"] is None or _text(row["ledger"]))
            or not (row["freeUntil"] is None or (isinstance(row["freeUntil"], str) and pe.date(row["freeUntil"])))
            or not (row.get("version") is None or _text(row["version"]))):
        raise ValueError
    return Entry(row["id"], row["workflow"], row["provider"], row["model"],
                 tuple(Level(v["effort"], v["score"]) for v in levels), row["fixedLevel"], row["reasoningParam"],
                 row["dailyCap"], row["ledger"], row["freeUntil"], row["timeLimitedFree"], row.get("version"))


def load(registry=REGISTRY, snapshot=SNAPSHOT):
    """Book from the route registry and the AA snapshot; raises pe.Invalid when either is malformed."""
    shot = load_snapshot(snapshot)
    try:
        raw = json.loads(registry.read_text(encoding="utf-8"))
        as_of, sources, rows = raw["asOf"], raw["sources"], raw["routes"]
        if (not isinstance(as_of, str) or not pe.date(as_of) or not isinstance(sources, dict) or not sources
                or not all(_text(k) and _text(v) for k, v in sources.items()) or not isinstance(rows, list) or not rows):
            raise ValueError
        routes = {}
        for row in rows:
            entry = _entry(row)
            if entry.id in routes:
                raise ValueError
            routes[entry.id] = entry
    except (OSError, ValueError, KeyError, TypeError):
        raise pe.Invalid("Invalid route registry") from None
    return Book(as_of, routes, shot)


def available(entry, today):
    """False once a time-limited free model is past its freeUntil date."""
    return entry.free_until is None or today.isoformat() <= entry.free_until


def rank(book, today):
    """Usable routes best first: score at the highest level (unknown last), then the soonest
    freeUntil (a model whose free period ends first is not forgotten), then id."""
    usable = [entry for entry in book.routes.values() if available(entry, today)]
    return sorted(usable, key=lambda e: (e.score is None, -(e.score or 0), e.free_until or "9999-12-31", e.id))


def route(book, route_id, level=0):
    """The registry route at one level (0 = highest)."""
    entry = book.routes[route_id]
    shared = sum(1 for other in book.routes.values() if other.provider == entry.provider) > 1
    chosen = entry.levels[level]
    return Route(entry.id, entry.model, chosen.effort, chosen.score, None if shared else entry.provider)


def _listed(model, table):
    """Values listed for a model: an exact id wins, else every id with the same normalized name."""
    if model in table:
        return [table[model]]
    key = aa.normalize(model)
    return [value for name, value in table.items() if key and aa.normalize(name) == key]


def report_score(book, report):
    """Score of the model + effort that wrote a report, or None. Aliases that disagree count
    at their highest, so an uncertain match never overstates the gap."""
    model, effort = report.get("model"), report.get("modelEffort")
    if not isinstance(model, str) or not model or not aa.known_effort(report):
        return None
    if aa.deepseek_v41(model):
        entry = book.routes.get("orca-v41-1214")
        if (entry is None or entry.provider != pe.ORCA_ROUTE or entry.version != "1214"
                or entry.model != pe.ORCA_1214_FREE_MODEL):
            return None
        return aa.verified_1214_score(report, ((level.effort, level.score) for level in entry.levels))
    registered = [entry for entry in book.routes.values()
                  if entry.id != "orca-v41-1214" and _listed(model, {entry.model: 0})]
    if registered:
        levels = [level.score for entry in registered for level in entry.levels if level.effort == effort]
        scores = [score for score in levels if score is not None]
        if scores:
            return max(scores)
        # Explicit null is authoritative. A different registry level can use a
        # historical rating only when its snapshot effort is independently known.
        if levels or aa.snapshot_known_effort(model) != effort:
            return None
    if not aa.snapshot_effort_agrees(model, effort):
        return None
    plain = _listed(model, book.snapshot.scores)
    return max(plain) if plain else None


def read_report(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def generated(report):
    try:
        stamp = dt.datetime.fromisoformat(str(report.get("generatedAt")))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def own(report, current_route):
    if current_route.provider is not None and report.get("provider") == current_route.provider:
        return True
    if current_route.name == "orca-v41-1214" and current_route.model == pe.ORCA_1214_FREE_MODEL:
        return report.get("provider") == pe.ORCA_ROUTE and report.get("model") in (
            pe.ORCA_1214_FREE_MODEL, pe.ORCA_1214_UPSTREAM_MODEL)
    key = aa.normalize(report.get("model"))
    return bool(key) and key == aa.normalize(current_route.model)


def classify(path, current_route, book, current, *, lower=True, stale=True):
    """(kind, priority, generatedAt) for one report path, or None when it is not a candidate."""
    if path.is_symlink():
        return None
    if not path.exists():
        return "missing", 0.0, None
    if not path.is_file():
        return None
    report = read_report(path)
    if report is None:
        return None
    stamp = generated(report)
    age = (current - stamp).total_seconds() / 86400 if stamp is not None and stamp <= current else None
    is_stale = age is not None and age >= STALE_DAYS
    if own(report, current_route) and not is_stale:
        return None
    value = report_score(book, report)
    gap = current_route.score - value if current_route.score is not None and value is not None else 0
    enough_gain = (
        gap >= ORCA_1214_MIN_SCORE_GAP
        if current_route.name == "orca-v41-1214" and current_route.model == pe.ORCA_1214_FREE_MODEL
        else gap > 0
    )
    if lower and enough_gain:
        kind = "lower-score"
    elif stale and is_stale:
        kind = "stale"
    else:
        return None
    return kind, round(max(0, gap) + AGE_WEIGHT * (age or 0), 6), stamp


def still(kind, path, current_route, book, current):
    """Re-check right before reserving and right before writing: same kind as planned.
    After a step down to a lower level, pass that level's route: the replacement must
    still be justified at the score actually used (missing and stale need no score)."""
    only = {"lower-score": dict(lower=True, stale=False), "stale": dict(lower=False, stale=True)}.get(kind, {})
    found = classify(path, current_route, book, current, **only)
    return found is not None and found[0] == kind


def plan(selected, output, current_route, book, current, *, lower=True, stale=True,
         has_segments=lambda company: False, skip=()):
    """[(kind, company)]: missing first, then lower-score and stale candidates by mixed priority."""
    missing, replace = [], []
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    for symbol, company in selected.items():
        if symbol in skip:
            continue
        found = classify(output / (symbol + ".json"), current_route, book, current, lower=lower, stale=stale)
        if found is None:
            continue
        kind, priority, stamp = found
        if kind == "missing":
            missing.append(company)
        else:
            replace.append((-priority, stamp or oldest, symbol, kind, company))
    missing.sort(key=lambda company: (not has_segments(company), company["symbol"]))
    replace.sort(key=lambda row: row[:3])
    return [("missing", company) for company in missing] + [(row[3], row[4]) for row in replace]


def remaining(selected, output, current_route, book, current):
    """Per-kind count of stocks still candidates after the run (both replacement kinds counted)."""
    left = dict.fromkeys(KINDS, 0)
    for symbol in selected:
        found = classify(output / (symbol + ".json"), current_route, book, current)
        if found is not None:
            left[found[0]] += 1
    return left


def planned(chosen):
    return {kind: sum(1 for k, _ in chosen if k == kind) for kind in KINDS}


def category_summary(chosen, counts, left):
    """One line per kind: planned / done / skipped / failed / still left."""
    total = planned(chosen)
    lines = []
    for kind in KINDS:
        title, done, rest = LABELS[kind]
        c = counts[kind]
        lines.append(f"{title}: planned {total[kind]} | {done} {c['written']} | skipped {c['skipped']} | "
                     f"failed {c['failed']} | {rest} {left[kind]}\n\n")
    return "".join(lines)


def policy_line(current_route, book, *, lower=True, stale=True):
    value = "unknown" if current_route.score is None else f"{current_route.score:g}"
    return (f"Route score: {value} ({current_route.model}, effort {current_route.effort or 'none sent'}) | "
            f"replace lower score ({'on' if lower else 'off'}), stale >= {STALE_DAYS} days ({'on' if stale else 'off'}) | "
            f"priority = max(0, route - report score) + {AGE_WEIGHT:g} x age days | "
            f"registry {book.as_of}, AA snapshot {book.snapshot.as_of}\n\n")


def step_down(book, route_id, level=0):
    """The next lower level of a route that can change its reasoning level, or None.
    Used only after a request timeout; fixed and single-level routes never step down."""
    entry = book.routes[route_id]
    if entry.fixed_level or entry.reasoning_param is None or level + 1 >= len(entry.levels):
        return None
    return route(book, route_id, level + 1)
