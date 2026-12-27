"""Merge validated SEC periods and persist the seeder's financials index."""

import math
import os
from datetime import timezone

from build_financials import (
    EPS_BASIC_CONCEPT, ISSUES, KEEP_ANNUAL, KEEP_QUARTERLY, LINE_TOTALS, MIN_SPLIT_RATIO, Q4_ISSUE, RESTATE_TOLERANCE,
    SAME_PERIOD_DAYS, SEC_CHECKED_KEY, SEC_FOREIGN_ISSUES, SOURCE_MIXED, VERSION,
    adjust_splits, adr_eps_factor, assign_fiscal_labels, carry_sec_market_checkpoint,
    clean_value, days_between, dedupe,
    eps_inconsistent, fill_q4_eps, financials_key, finite_number, followed_rows, fiscal_label_eligible_ends,
    fy_end_month, index_item, keep_filed_loss_signs, known_splits, load_document, market_of, merge_events, merge_revisions,
    merge_section, parse_day, parse_splits, period, quality, read_sections, relative_change,
    repair_split_eps, resolve_eps_basis, revision, share_jump, shares_of, split_basis, split_factors, write_section,
)
from build_valuation_us import read_json, write_atomic
import sec_bank_revenue as bank
import sec_ifrs
from sec_parse import (
    CONCEPTS, CONTINUING_TOLERANCE, CURRENCY, EXISTENCE_FIELDS, GATE_FIELDS, GATE_YEARS, IMPLIED_MIN_EPS,
    LP_UNIT_EPS_CONCEPT, OVERLAP_DAYS,
    Q4_PER_SHARE_FIELDS, SEC_ISSUES, SRC, YAHOO_MATCH_DAYS, YAHOO_QUARTER_MATCH_DAYS, scale_sec_to_adr,
)


SAME_BASIS = 0.001              # two figures of one filing, one of them moved over a split


def _window(frequency):
    return YAHOO_MATCH_DAYS if frequency == "annual" else YAHOO_QUARTER_MATCH_DAYS


def _match_section(periods, new, frequency):
    """
    {index of a SEC period in `new`: [indexes of the stored periods it replaces]}. Every stored period
    (SEC or Yahoo) within YAHOO_MATCH_DAYS (annual) / YAHOO_QUARTER_MATCH_DAYS (quarterly) of a SEC period
    goes to its NEAREST SEC period (ties: the earlier one), and a SEC period takes all of them: two
    periods of one calendar are ≥ 80 days apart, so whatever lies this close is the same fiscal period
    (Yahoo's month-end re-label, an empty duplicate of it — AZO 2026-04-30 next to 2026-05-31 — or a
    stored SEC period whose end an earlier seed aligned to Yahoo's label).
    """
    window = _window(frequency)
    pairs = sorted(
        (distance, index, j)
        for j, item in enumerate(new)
        for index, p in enumerate(periods)
        for distance in [abs(days_between(p["end"], item["end"]))]
        if distance <= window
    )
    decided, matches = set(), {}
    for distance, index, j in pairs:
        if index in decided:
            continue
        decided.add(index)          # its nearest SEC period (ties: the earlier one) decides
        matches.setdefault(j, []).append((distance, periods[index]["end"], index))
    return {j: [index for _, _, index in sorted(hits)] for j, hits in matches.items()}


def _has_values(item):
    return any(value is not None for value in item["values"].values())


def _aligned_end(end, targets, latest):
    """
    The end date a SEC period is written with. build_financials.merge_section treats only ±5 days as one
    period and appends a Yahoo period dated after the latest SEC period: a SEC period that absorbed a
    LATER label more than SAME_PERIOD_DAYS away (NVDA 2026-01-25 / Yahoo 2026-01-31, CSCO 07-25 / 07-31,
    AZO 05-09 / 05-31) would get that label back as a duplicate on the next Yahoo run when the label lies
    after the latest SEC end `latest`. Such a period keeps its SEC values but takes the label: a non-empty
    Yahoo period first, else a stored SEC period already aligned by an earlier seed (re-seeding repeats
    the alignment), else an empty Yahoo period; the nearest of them. Every other period keeps its SEC end.
    """
    later = [t for t in targets if days_between(end, t["end"]) > SAME_PERIOD_DAYS]
    if not later or latest is None:
        return end

    def preference(target):
        rank = 0 if target["src"] != SRC and _has_values(target) else 1 if target["src"] == SRC else 2
        return rank, abs(days_between(end, target["end"])), target["end"]
    label = min(later, key=preference)["end"]
    return label if label > latest else end


def _merge_section(old, new, frequency, today_iso):
    """
    Stored periods + SEC periods → (periods ascending, new revisions, renamed {old end: new end}, counts,
    aligned {written end: SEC end}). Every SEC period replaces the stored periods _match_section assigns
    to it (written at _aligned_end); stored Yahoo periods left that overlap a SEC period of the new
    extraction (closer than OVERLAP_DAYS: another calendar after a fiscal-year change, FERG 2025-04-30
    next to the recast 2025-03-31) are dropped too.
    """
    keep = KEEP_ANNUAL if frequency == "annual" else KEEP_QUARTERLY
    periods = [period(p["end"], p["values"], p["src"], p["extra"]) for p in old]
    renamed, revisions, aligned = {}, [], {}
    counts = {"replacedYahoo": 0, "replacedSec": 0, "keptYahoo": 0, "keptSec": 0, "droppedYahoo": 0,
              "droppedOverlap": 0}
    result = []
    assigned = _match_section(periods, new, frequency)
    matched = {index for indexes in assigned.values() for index in indexes}
    sec_ends = [item["end"] for item in new] + [
        p["end"] for index, p in enumerate(periods) if p["src"] == SRC and index not in matched
    ]
    latest = max(sec_ends) if sec_ends else None
    for j, item in enumerate(new):
        targets = [periods[index] for index in assigned.get(j, ())]
        end = _aligned_end(item["end"], targets, latest)
        if end != item["end"]:
            aligned[end] = item["end"]
        extra = {}
        for target in targets:
            counts["replacedSec" if target["src"] == SRC else "replacedYahoo"] += 1
            if target["src"] != SRC:
                for name in EXISTENCE_FIELDS:
                    if name == "revenue" and bank.computed(item):
                        continue        # the stored figure stays, see below
                    old_value, new_value = target["values"].get(name), item["values"].get(name)
                    if old_value is not None and new_value is not None:
                        if relative_change(old_value, new_value) > RESTATE_TOLERANCE:
                            # Same orientation as build_financials.merge_section: old = SEC, new = Yahoo,
                            # so a later Yahoo run records the identical revision and it de-duplicates.
                            revisions.append(revision("yahoo-differs", frequency, end, name,
                                                      new_value, old_value, today_iso))
            # Unknown per-period columns of the stored period survive; SEC's own columns win
            extra.update(target["extra"])
            if target["end"] != end:
                renamed[target["end"]] = end
        extra.pop(bank.COLUMN, None)
        extra.pop("epsClass", None)     # receipts of the EPS replaced here; fill_us_class_eps.py fills it again
        extra.pop(LINE_TOTALS, None)     # added up again by sec_history_heal where SEC still has no total
        extra.update(item["extra"])
        values = dict(item["values"])
        # A bank's computed revenue fills a gap, it never replaces a stored revenue of another definition
        kept = next((t for t in targets if t["values"].get("revenue") is not None and not bank.computed(t)),
                    None) if bank.computed(item) else None
        if kept:
            values["revenue"] = kept["values"]["revenue"]
            del extra[bank.COLUMN]
            origin = (kept["extra"].get("fieldSrc") or {}).get("revenue", kept["src"])
            if origin != SRC:
                extra["fieldSrc"] = {**(extra.get("fieldSrc") or {}), "revenue": origin}
        # SEC remains authoritative for its own cells; retain separately attributed
        # annual Yahoo gap fills when this filing still has no value for them.
        if frequency == "annual" and extra.get("yahooAnnualBackfill"):
            sources = dict(extra.get("fieldSrc") or {})
            locks = dict(extra["yahooAnnualBackfill"])
            for name, value in extra["yahooAnnualBackfill"].items():
                if values.get(name) is None:
                    values[name] = value
                    sources[name] = "yahoo"
                else:
                    sources[name] = SRC
                    locks.pop(name, None)
            extra["yahooAnnualBackfill"] = locks
            extra["fieldSrc"] = sources
        if item["extra"].get("secKeepAsReported"):
            values = dict(targets[0]["values"]) if targets else {}
            for name in Q4_PER_SHARE_FIELDS:
                values.pop(name, None)
        # A single newly parsed row cannot settle a marked year. Reconcile the original
        # stored periods together against the full comparative table in the nightly pass.
        if len(targets) == 1 and targets[0]["extra"].get("yearBasis"):
            target = targets[0]
            marks = target["extra"]["yearBasis"]
            for field in ("revenue", "netIncome"):
                if marks.get(field):
                    values[field] = target["values"].get(field)
            # Accept newly filed EPS so a later complete set can lift the EPS hold.
            if marks.get("epsDiluted") and frequency == "quarterly" and item["extra"].get("derived"):
                for field in Q4_PER_SHARE_FIELDS:
                    values[field] = target["values"].get(field)
        if frequency == "quarterly" and len(targets) == 1 and targets[0]["src"] == SRC:
            for name, proof in item.get("q4Review", {}).items():
                from sec_recast_q4 import KIND, residuals
                previous = targets[0]["values"].get(name)
                if previous is None or previous == values.get(name):
                    continue
                old_extra = targets[0]["extra"]
                if (not proof or values.get(name) != proof["annual"] - proof["nineMonth"]
                        or old_extra.get("derived") != 1 or name in ((old_extra.get("filedQuarter") or {}).get("fields") or {})
                        or (old_extra.get("fieldSrc") or {}).get(name, SRC) != SRC
                        or previous not in (*residuals(proof), proof["originalAnnual"] - proof["originalNineMonth"])):
                    if old_extra.get("derived"):
                        extra["derived"] = old_extra["derived"]
                    values[name] = previous
                    continue
                record = revision(KIND, frequency, end, name, previous, values[name], today_iso)
                record.update(secEnd=item["end"], **proof)
                revisions.append(record)
        result.append(period(end, values, SRC, extra))
    gap = OVERLAP_DAYS[frequency]
    for index, item in enumerate(periods):
        if index in matched:
            continue
        if item["src"] != SRC and any(abs(days_between(item["end"], other["end"])) < gap for other in new):
            counts["droppedOverlap"] += 1
            continue
        counts["keptSec" if item["src"] == SRC else "keptYahoo"] += 1
        result.append(item)
    result.sort(key=lambda p: p["end"])
    # Same cap as build_financials.merge_section: oldest non-SEC periods go first, SEC never
    while len(result) > keep and result[0]["src"] != SRC:
        counts["keptYahoo"] -= 1
        counts["droppedYahoo"] += 1
        del result[0]
    return result, revisions, renamed, counts, aligned


def _dedupe_labels(annual, quarterly):
    """
    Final pass after the fiscal labels: a Yahoo period carrying the fiscal year (annual) or (fiscal year,
    quarter) of a SEC period is a duplicate of it and goes (SEC is kept) → number dropped. Two SEC periods
    with one label (a fiscal-year change) are left alone.
    """
    dropped = 0
    for periods, label in ((annual, lambda p: p["fy"]),
                           (quarterly, lambda p: None if p["fq"] is None else (p["fy"], p["fq"]))):
        taken = {label(p) for p in periods if p["src"] == SRC}
        kept = [p for p in periods if p["src"] == SRC or label(p) is None or label(p) not in taken]
        dropped += len(periods) - len(kept)
        periods[:] = kept
    return dropped


def _level_rank(level):
    return {"limited": 0, "partial": 1, "good": 2}.get(level, 0)


def _suffix_factor(usable, end, ratio):
    """The product of a suffix of the split events after `end` closest to `ratio` (what adjust_splits applied)."""
    best, factor = 1, 1
    for _, split in reversed([event for event in usable if event[0] > end]):
        factor *= split
        if abs(math.log(factor / ratio)) < abs(math.log(best / ratio)):
            best = factor
    return best


def _on_stored_basis(new, stored, events):
    """
    SEC's figures of the stored SEC periods on the share basis the file already has, in place, where the two differ by
    exactly a known split. adjust_splits cannot tell: next to shares issued since, no count is close to its neighbour's.
    Returns True if anything changed.
    """
    changed = False
    for frequency in ("annual", "quarterly"):
        rows = {p["extra"].get("secEnd") or p["end"]: p["values"] for p in stored[frequency] if p["src"] == SRC}
        for item in new[frequency]:
            ours, filed, row = rows.get(item["end"]) or {}, item["values"], 1
            factors = [1, *split_factors(events, item["end"])]
            for name in ("dilutedShares", *Q4_PER_SHARE_FIELDS):        # one report may restate the count alone
                own, value = ours.get(name), filed.get(name)
                if not own or not value:
                    continue
                count = name == "dilutedShares"
                # An EPS moved over a split keeps the rounding of its first filing: then the count's factor holds
                by = next((by for by in factors if abs(value * by / own - 1) <= SAME_BASIS and count or not count
                           and abs(value / by - own) <= SAME_BASIS * abs(own) + .00011), row)
                if count:
                    row = by
                if by != 1:
                    filed[name] = own if count else round(value / by, 4) + 0.0
                    changed = True
    return changed


def _adjust_splits(annual, quarterly, events, followed=None):
    """
    build_financials.adjust_splits([annual, quarterly], events), in place, plus the SEC quarters that
    hold EPS but no share count (Q4 = annual − Q1..Q3, which has no diluted share count): adjust_splits
    cannot see them, so they take the split factor just applied to the annual period ending within
    SAME_PERIOD_DAYS (the Q4 value is on the annual figure's basis, see _Facts.q4_per_share).
    Returns True if anything changed.
    """
    before = {id(item): shares_of(item) for item in annual}
    if not adjust_splits([annual, quarterly], events, followed):
        return False
    usable = sorted(
        (day, ratio) for day, ratio in events if ratio >= MIN_SPLIT_RATIO or ratio <= 1 / MIN_SPLIT_RATIO
    )
    factors = []
    for item in annual:
        old, new = before.get(id(item)), shares_of(item)
        if old and new and new != old:
            factor = _suffix_factor(usable, item["end"], new / old)
            if factor != 1:
                factors.append((item["end"], factor))
    for item in quarterly:
        if item["src"] != SRC or shares_of(item) is not None:
            continue
        factor = next((f for end, f in factors if abs(days_between(end, item["end"])) <= SAME_PERIOD_DAYS), None)
        if factor is None:
            continue
        for name in Q4_PER_SHARE_FIELDS:
            if item["values"].get(name) is not None:
                item["values"][name] = round(item["values"][name] / factor, 4) + 0.0
    return True


def _implied_shares(annual, quarterly):
    """
    Gives every SEC period that has no diluted share count but an EPS (diluted, else basic; |EPS| ≥
    IMPLIED_MIN_EPS) and a net income of the same sign the implied count |net income / EPS|, IN PLACE,
    → the periods changed (the caller deletes the count again after the split step, it is never written).
    GOOGL / GOOG tag no share count without a class dimension: without this the pre-split EPS (2019:
    49.16 next to 2020: 2.93) would never trigger a split check (share_jump) nor be adjusted
    (adjust_splits only sees periods with a count). Q4 quarters (ending within SAME_PERIOD_DAYS of an
    annual period) are left out: _adjust_splits gives them their annual period's factor.
    """
    year_ends = [p["end"] for p in annual]
    changed = []
    for periods, frequency in ((annual, "annual"), (quarterly, "quarterly")):
        for item in periods:
            values = item["values"]
            if item["src"] != SRC or shares_of(item) is not None:
                continue
            if frequency == "quarterly" and any(abs(days_between(end, item["end"])) <= SAME_PERIOD_DAYS
                                                for end in year_ends):
                continue
            eps = values.get("epsDiluted") if values.get("epsDiluted") is not None else values.get("epsBasic")
            income = values.get("netIncome")
            if not eps or not income or (eps > 0) != (income > 0) or abs(eps) < IMPLIED_MIN_EPS:
                continue
            values["dilutedShares"] = abs(income / eps)
            changed.append(item)
    return changed


def _lp_unit_value(facts, item):
    """The partnership per-unit EPS of the period (its SEC end, else its end; nearest within SAME_PERIOD_DAYS)."""
    end = item.get("extra", {}).get("secEnd") or item["end"]
    near = [(abs(days_between(day, end)), day) for day in facts if abs(days_between(day, end)) <= SAME_PERIOD_DAYS]
    return facts[min(near)[1]] if near else None


def fill_lp_unit_eps(annual, quarterly, facts):
    """
    Fill the null epsBasic of SEC periods, in place, with the partnership's per-unit net income
    (sec_parse.lp_unit_eps: SEC-reported annual and 3-month 10-Q values, never derived), after every other step
    of the merge, so nothing else the merge does sees it. A value is taken only when:
    - the period is a SEC period without epsBasic (no value is ever replaced);
    - the quarter is not a fourth quarter (fq 4, or ending with an annual period): Q4 EPS is another decision;
    - the period's own net income and diluted share count exist, net income has the value's sign, and the value
      is within CONTINUING_TOLERANCE of net income / diluted shares (the same test as a continuing-operations
      EPS standing in for the EPS): a pre-split or otherwise other-basis value, or a partnership whose general
      partner takes a share of net income, stays null.
    A filled period records the concept in extra[EPS_BASIC_CONCEPT]. → [(frequency, end)] filled.
    """
    filled = []
    year_ends = [p["end"] for p in annual]
    for frequency, periods in (("annual", annual), ("quarterly", quarterly)):
        table = (facts or {}).get(frequency) or {}
        if not table:
            continue
        for item in periods:
            values = item["values"]
            if item["src"] != SRC or values.get("epsBasic") is not None:
                continue
            if frequency == "quarterly" and (item.get("fq") == 4 or any(
                    abs(days_between(end, item["end"])) <= SAME_PERIOD_DAYS for end in year_ends)):
                continue
            value = _lp_unit_value(table, item)
            income, shares = values.get("netIncome"), values.get("dilutedShares")
            if value is None or not value or not income or not shares or (value > 0) != (income > 0):
                continue
            if abs(value - income / shares) > CONTINUING_TOLERANCE * abs(value):
                continue
            values["epsBasic"] = clean_value(value)
            item.setdefault("extra", {})[EPS_BASIC_CONCEPT] = LP_UNIT_EPS_CONCEPT
            filled.append((frequency, item["end"]))
    return filled


def merge_into_document(previous, sec, key, now, fetch_splits=None):
    """
    Merge one SecResult into the stored document (None for a new file) → (document or None, info).

    previous: the stored file's JSON (not modified). If build_financials.read_sections rejects it
      (or its symbol is another stock's) the document is built from SEC alone and info["status"] is
      "corrupt-previous": the caller should not overwrite such a file without an explicit decision.
    key: the file key (build_financials.financials_key form, US market).
    now: aware datetime of the run (naive = UTC); generatedAt / checkedAt / revision dates.
    fetch_splits: None, or fetch_splits() → Yahoo chart payload (events=split), as
      build_financials.update_document takes it. Called at most once, only when diluted share counts
      still jump after the stored split events were applied; any exception it raises is caught.

    Splits: companyfacts EPS / share counts are as reported, so periods before a split are on the
    old basis unless a later filing restated them. The stored events (+ the fetched ones) adjust
    them with build_financials.adjust_splits; split.adjusted (and the "split-adjusted" issue) stays
    true forever once set.

    info: {"status": "ok" | "skipped" | "corrupt-previous", "reason", "previous": "missing" | "ok" |
      "corrupt", "counts": {...}, "issues": [...], "level", "shareJump", "chart", "chartError",
      "splitAdjusted", "splitEvents"}. shareJump: adjacent diluted share counts still jump and no
      split check succeeded (the chart fetch failed, or without fetch_splits the file has no split
      events): the values are left as reported (split-check-pending). chart: None (not requested) |
      "fetched" | "failed" (chartError: the reason). splitAdjusted: values were adjusted in this
      merge. splitEvents: number of split events in the document. dropped: SecResult.dropped (values
      left null as implausible). counts also hold droppedOverlap / droppedDuplicate (stored Yahoo
      periods overlapping a SEC period / carrying its fiscal label).
    A stored adrRatio (foreign reporter, EPS per ADR): the SEC values are put on that basis first (EPS × k,
    diluted share count ÷ k), so the file keeps one EPS basis across reruns.
    Returns (None, info) when sec.skip is set, the key is not a US key, or the stored file is in
    another currency than USD.
    """
    info = {"status": "ok", "reason": None, "previous": "missing", "counts": {}, "issues": [],
            "level": None, "shareJump": False, "chart": None, "chartError": None,
            "splitAdjusted": False, "splitEvents": 0, "dropped": {}}
    if sec.skip:
        info.update(status="skipped", reason=sec.skip)
        return None, info
    if financials_key(key) != key or market_of(key) != "US":
        info.update(status="skipped", reason="not-a-us-key")
        return None, info
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    today_iso = now.date().isoformat()

    stored = None
    if previous is not None:
        try:
            stored = read_sections(previous)
            if previous.get("symbol") not in (None, key):
                raise ValueError(f"symbol {previous.get('symbol')!r}")
            info["previous"] = "ok"
        except ValueError as error:
            stored = None
            info.update(status="corrupt-previous", reason=str(error), previous="corrupt")
    # The domestic USD writer can apply a known ADR factor, not discover one.
    # Reconcile an unproven basis via the matching-currency foreign upgrade instead.
    migrated_foreign = bool(stored and previous.get("currencyHistory") and previous.get("foreignReporter"))
    if migrated_foreign and (adr_eps_factor(previous) is None or previous["adrRatio"].get("basis") != "ADR"):
        info.update(status="skipped", reason="confirmed foreign currency history; use the foreign SEC upgrade")
        return None, info
    if stored is not None and stored["currency"] not in (None, CURRENCY):
        info.update(status="skipped", reason=f"stored currency {stored['currency']}")
        return None, info
    if stored is None:
        stored = read_sections({"version": VERSION})

    if sec.prefer_latest_filing and info["previous"] == "ok":
        from sec_restatements import overlay_document
        document = overlay_document(previous, sec.annual, sec.quarterly, sec.restatement_revisions, now,
                                    factor=adr_eps_factor(previous))
        info.update(issues=document.get("quality", {}).get("issues", []),
                    level=document.get("quality", {}).get("level"))
        return keep_filed_loss_signs(document, now.date().isoformat(), previous), info

    # The newest 20 annual / 60 quarterly SEC periods (copies: the SecResult is never modified)
    new = {
        "annual": sorted(sec.annual, key=lambda p: p["end"])[-KEEP_ANNUAL:],
        "quarterly": sorted(sec.quarterly, key=lambda p: p["end"])[-KEEP_QUARTERLY:],
    }
    if sec.prefer_latest_filing:
        # Refresh every existing comparable row, even outside the normal refresh cap:
        # a retained old Q4 must not escape the basis check beside a restated annual.
        for frequency, items in (("annual", sec.annual), ("quarterly", sec.quarterly)):
            selected_ends = {p["end"] for p in new[frequency]}
            new[frequency] += [p for p in items if p["end"] not in selected_ends and any(
                abs(days_between(p["end"], old["end"])) <= _window(frequency) for old in stored[frequency]
            )]
    new = {
        frequency: [{**p, **period(p["end"], p["values"], SRC, p["extra"])} for p in items]
        for frequency, items in new.items()
    }
    # A foreign reporter's file holds EPS per ADR (adrRatio, see build_financials.resolve_eps_basis): SEC's
    # per-ordinary-share values go onto that basis too, or the next Yahoo run and this one would mix them
    adr_factor = adr_eps_factor(previous) if info["previous"] == "ok" else None
    if adr_factor not in (None, 1):
        for items in new.values():
            for item in items:
                scale_sec_to_adr(item["values"], adr_factor)
    counts = {"secAnnual": len(new["annual"]), "secQuarterly": len(new["quarterly"]),
              "trimmedSec": len(sec.annual) + len(sec.quarterly) - len(new["annual"]) - len(new["quarterly"])}
    # Stored SEC quarters of a calendar this extraction left out (_drop_colliding_quarters) go too,
    # otherwise an earlier seed would keep them forever
    dropped = [day.isoformat() for day in sec.dropped_quarters]
    old_quarters = [
        p for p in stored["quarterly"]
        if p["src"] != SRC or not any(abs(days_between(p["end"], day)) <= SAME_PERIOD_DAYS for day in dropped)
    ]
    counts["droppedSec"] = len(stored["quarterly"]) - len(old_quarters)
    split = (previous.get("split") or {}) if info["previous"] == "ok" else {}
    rebased = _on_stored_basis(new, stored, known_splits({**split, "events": stored["events"]}))
    sections, revised, renamed, aligned = {}, [], {}, {}
    for frequency in ("annual", "quarterly"):
        merged, revisions, moved, section_counts, aligned[frequency] = _merge_section(
            stored[frequency] if frequency == "annual" else old_quarters, new[frequency], frequency, today_iso
        )
        sections[frequency], renamed[frequency] = merged, moved
        revised += revisions
        for name, value in section_counts.items():
            counts[name] = counts.get(name, 0) + value
    annual, quarterly = sections["annual"], sections["quarterly"]
    bank.settle(sections, sec.bank_revenue)

    # Splits, exactly as build_financials.update_document: the stored events put pre-split SEC values
    # (companyfacts are as originally reported) on today's basis; if share counts still jump, the
    # chart events are fetched once (fetch_splits) and applied too. A failed fetch leaves the values
    # as reported (never raises, prints nothing: info["chart"] / info["chartError"] tell the caller).
    # SEC periods without a diluted share count take an implied one for this step only (_implied_shares).
    implied = _implied_shares(annual, quarterly)
    events = stored["events"]
    followed = followed_rows(stored, split)
    adjusted = _adjust_splits(annual, quarterly, events, followed) or rebased
    if fetch_splits is not None and share_jump([annual, quarterly]):
        try:
            fetched = parse_splits(fetch_splits())
        except Exception as error:  # noqa: BLE001 - keep the SEC values as reported
            info.update(chart="failed", chartError=f"{type(error).__name__}: {error}")
        else:
            info["chart"] = "fetched"
            events = merge_events(events, fetched)
            adjusted = _adjust_splits(annual, quarterly, events, followed) or adjusted
    info["splitAdjusted"], info["splitEvents"] = adjusted, len(events)
    adjusted = adjusted or stored["adjusted"]
    # Still unexplained share-count jump: no split check succeeded (fetch failed, or none was possible
    # and no events are stored). A jump left after a successful check is a real share-count change.
    if info["chart"] == "failed":
        info["shareJump"] = share_jump([annual, quarterly])
    elif info["chart"] is None:
        info["shareJump"] = not events and share_jump([annual, quarterly])
    for item in implied:
        del item["values"]["dilutedShares"]

    # A filed transition also anchors the next full year in the SEC seeder.
    from us_fiscal_basis import authoritative_fy_end_month, fiscal_transition

    transition = fiscal_transition(key, today_iso)
    end_month = (authoritative_fy_end_month(annual, transition) if transition else None) or fy_end_month(
        [p["end"] for p in annual])
    eligible_ends = fiscal_label_eligible_ends(annual, quarterly)
    assign_fiscal_labels(
        annual, quarterly, fallback_end_month=end_month, eligible_quarter_ends=eligible_ends,
        prefer_sec=transition is not None, transition=transition,
    )
    counts["droppedDuplicate"] = _dedupe_labels(annual, quarterly)
    # Q4 EPS on the basis the periods hold now (split adjusted, fiscal labels set): extraction could not derive
    # it across a split (an annual EPS restated after the split next to Q1..Q3 still pre-split, NFLX 2023-2024),
    # and the same rule as repair_q4_eps.py applies to the stored file (build_financials.fill_q4_eps)
    q4_filled = bool(fill_q4_eps(annual, quarterly))
    # A partnership's per-unit EPS fills epsBasic gaps last (domestic files on the SEC basis only)
    if adr_factor in (None, 1) and not migrated_foreign and "foreign-filer" not in sec.issues:
        counts["lpUnitEps"] = len(fill_lp_unit_eps(annual, quarterly, getattr(sec, "lp_unit_eps", None)))

    revisions = merge_revisions(stored["revisions"], revised, annual, quarterly, renamed)
    # (frequency, SEC end) of the SEC periods written: an aligned period counts under its SEC end
    kept = {
        (frequency, aligned[frequency].get(p["end"], p["end"]))
        for frequency, items in (("annual", annual), ("quarterly", quarterly)) for p in items if p["src"] == SRC
    }
    fresh = {(frequency, p["end"]) for frequency, items in new.items() for p in items} & kept
    sec_issues = set()
    for identity in sorted(fresh):
        sec_issues |= sec.period_issues.get(identity, set())
    if "foreign-filer" in sec.issues:
        sec_issues.add("foreign-filer")
    if q4_filled:
        sec_issues.add(Q4_ISSUE)
    # Stored SEC periods this run did not produce keep the SEC codes the stored file reported
    retained = bool(kept - fresh)
    previous_quality = previous.get("quality") if info["previous"] == "ok" else None
    if retained and isinstance(previous_quality, dict) and isinstance(previous_quality.get("issues"), list):
        sec_issues |= {code for code in previous_quality["issues"] if code in SEC_ISSUES}
    sec_issues.discard("eps-inconsistent")
    if any(eps_inconsistent(item["values"]) for item in annual):
        sec_issues.add("eps-inconsistent")

    flags = {r["kind"] for r in revisions}
    if adr_factor not in (None, 1):
        flags.add("adr-eps-rescaled")
    if "capex-sign" in sec_issues:
        flags.add("capex-sign")
    if adjusted:
        flags.add("split-adjusted")
    if migrated_foreign:
        flags.add("currency-changed")
    grade = quality(annual, quarterly, flags, migrated_foreign)
    grade["issues"] += sorted(code for code in sec_issues if code not in ISSUES)
    # Quality gates: ≥ 4 annual points of each GATE_FIELDS field, else partial / limited
    short = any(
        sum(1 for item in annual if item["values"].get(name) is not None) < GATE_YEARS for name in GATE_FIELDS
    )
    if short:
        mismatch = "quarter-annual-mismatch" in grade["issues"]
        gate = "limited" if len(annual) < 2 or mismatch else "partial"
        if _level_rank(gate) < _level_rank(grade["level"]):
            grade["level"] = gate
    if revisions:
        grade["revisions"] = revisions

    import build_financials as fin
    fin.preserve_backfill_quality(previous, grade, annual)
    document = {
        "version": VERSION,
        "symbol": key,
        "market": "US",
        "currency": CURRENCY,
        "foreignReporter": migrated_foreign,
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "checkedAt": today_iso,
        "source": SOURCE_MIXED,
        "fyEndMonth": end_month or 12,
        "annual": write_section(annual, stored["extras"]["annual"], False),
        "quarterly": write_section(quarterly, stored["extras"]["quarterly"], True),
        "split": {"adjusted": adjusted, "events": events, **(
            split_basis(split) if stored["adjusted"] else {})},
        "quality": grade,
    }
    for name, value in stored["other"].items():
        document.setdefault(name, value)
    document["secConcepts"] = _sec_concepts(sec, fresh, stored["other"].get("secConcepts") if retained else None)
    # The revenue order chosen by the Yahoo arbiter (or reused from the stored file), for the next
    # seed (reference_from_document); describes this extraction, so a stored one is never carried over
    arbiter = {name: list(order) for name, order in sorted((sec.arbiter or {}).items())
               if name in CONCEPTS and isinstance(order, list)}
    if arbiter:
        document["secConcepts"]["arbiter"] = arbiter

    counts.update(annual=len(annual), quarterly=len(quarterly), yahooDiffers=len(revised))
    info.update(counts=counts, issues=list(grade["issues"]), level=grade["level"], dropped=dict(sec.dropped))
    if sec.prefer_latest_filing:
        from sec_restatements import preserve_quality
        audit = []
        written_ends = {frequency: {raw: written for written, raw in mapping.items()}
                        for frequency, mapping in aligned.items()}
        for entry in sec.restatement_revisions:
            if (entry["period"], entry["end"]) not in fresh:
                continue
            revision_entry = dict(entry)
            end = written_ends[entry["period"]].get(entry["end"], entry["end"])
            if end != entry["end"]:
                revision_entry.update(end=end, secEnd=entry["end"])
            audit.append(revision_entry)
        preserve_quality(document, previous, audit, today_iso)
        info["issues"] = list(document["quality"]["issues"])
    if transition:
        document["fiscalCalendarFiling"] = transition
    return keep_filed_loss_signs(document, now.date().isoformat(), previous), info


def reference_from_document(document):
    """
    The stored file (None, Yahoo-only or already seeded) → extract_periods' `reference`, or None:
    "annual": revenue of its Yahoo annual periods; "differs": the Yahoo revenue of its annual
    "yahoo-differs" revisions (the newest seen per end); "arbiter": secConcepts["arbiter"] (the stored
    arbiter decision). Read-only; an unreadable file gives None.
    """
    if not isinstance(document, dict):
        return None
    try:
        sections = read_sections(document)
    except ValueError:
        return None
    annual = {
        p["end"]: p["values"]["revenue"] for p in sections["annual"]
        if p["src"] != SRC and finite_number(p["values"].get("revenue")) is not None
    }
    differs = {}
    revisions = [
        r for r in sections["revisions"]
        if r.get("kind") == "yahoo-differs" and r.get("period") == "annual" and r.get("field") == "revenue"
        and finite_number(r.get("new")) is not None
    ]
    for item in sorted(revisions, key=lambda r: (str(r.get("seen")), r["end"], float(r["new"]))):
        differs[item["end"]] = item["new"]
    concepts = document.get("secConcepts")
    stored = concepts.get("arbiter") if isinstance(concepts, dict) else None
    arbiter = {name: [c for c in order if isinstance(c, str)] for name, order in stored.items()
               if name in CONCEPTS and isinstance(order, list)} if isinstance(stored, dict) else {}
    return {"annual": annual, "differs": differs, "arbiter": arbiter}


def _sec_concepts(sec, identities, stored):
    """{field: sorted concepts} used by the SEC periods written now (+ the stored map, if given)."""
    concepts = {}
    for identity in sorted(identities):
        for name, names in (sec.period_concepts.get(identity) or {}).items():
            concepts.setdefault(name, set()).update(names)
    if isinstance(stored, dict):
        for name, names in stored.items():
            if name in CONCEPTS and isinstance(names, list):
                concepts.setdefault(name, set()).update(n for n in names if isinstance(n, str))
    return {name: sorted(concepts[name]) for name in CONCEPTS if concepts.get(name)}


def read_index(out_dir):
    """<out_dir>/index.json → (state, index): "ok" (version 1, items an object), "absent" or "unreadable"."""
    path = os.path.join(out_dir, "index.json")
    if not os.path.exists(path):
        return "absent", None
    index = read_json(path)
    if not isinstance(index, dict) or index.get("version") != VERSION or not isinstance(index.get("items", {}), dict):
        return "unreadable", None
    return "ok", index


def update_index(out_dir, documents, today_iso, checks=None):
    """
    Update items[KEY] of an EXISTING <out_dir>/index.json for the documents written by this run
    (build_financials.index_item with the entry's own checkedAt / lastListed) and for the --due checks
    (checks: {KEY: date of the SEC check}, stored as SEC_CHECKED_KEY). Everything else in the file is kept,
    and an item keeps its SEC check date unless this run sets a new one.
    → (state, count, bytes): state "absent" (never created), "unreadable" (left untouched), "updated" or
    "unchanged".
    """
    state, index = read_index(out_dir)
    if state != "ok":
        return state, 0, 0
    checks = checks or {}
    if not documents and not checks:
        return "unchanged", 0, 0
    items = dict(index.get("items") or {})
    touched = sorted(set(documents) | set(checks))
    for key in touched:
        known = items.get(key) if isinstance(items.get(key), dict) else {}
        if key in documents:
            listed = known.get("lastListed") if parse_day(known.get("lastListed")) else today_iso
            item = index_item(documents[key], known.get("checkedAt"), listed)
            if today := parse_day(today_iso):
                carry_sec_market_checkpoint(item, known, key, documents[key], today)
        elif known:
            item = dict(known)
        else:
            # checked without an item yet (the Yahoo run gives every file one): built from the file itself
            status, document = load_document(os.path.join(out_dir, key + ".json"), key)
            if status != "ok":
                continue
            item = index_item(document, None, today_iso)
        if key in checks:
            item[SEC_CHECKED_KEY] = checks[key]
        elif SEC_CHECKED_KEY in known:
            item[SEC_CHECKED_KEY] = known[SEC_CHECKED_KEY]
        # Dates kept by refresh_sec_eps_gaps.py; without them the next run checks the same files again
        for name in ("secGapCheckedAt", "secFillCheckedAt"):
            if isinstance(known.get(name), str):
                item[name] = known[name]
        items[key] = item
    index["items"] = dict(sorted(items.items()))
    return "updated", len(touched), write_atomic(os.path.join(out_dir, "index.json"), index)


def _eps_detail(state, ratio, reason):
    """The EPS basis of an --upgrade merge, as the log says it."""
    if state == "rescaled":
        text = f"EPS basis: SEC EPS x {ratio['epsFactor']:g} (per ADR)"
    elif state == "unity":
        text = "EPS basis: ADR ratio 1, SEC and Yahoo EPS agree"
    elif state == "replaced":
        text = "EPS basis: no ADR ratio, SEC EPS and share counts dropped, Yahoo's kept"
    else:
        text = "EPS: nothing to compare"
    return text + (f" ({reason})" if reason else "")


def upgrade_document(previous, sec, key, now, fetch_splits=None):
    """
    --upgrade: the stored Yahoo-only file (previous) merged with the SEC document of the same ticker (sec: the
    sec_ifrs.build_foreign_document result) → (document, info). Nothing is written here.

    info: status ("upgraded" or "currency-changed"), epsBasis (resolve_eps_basis state, None: nothing to compare),
    adrRatio, detail (the log text), counts, level, splitAdjusted, shareJump, chart, chartError.

    - Currency differs from the Yahoo file's: the SEC document alone, with quality "currency-changed"; Yahoo's
      amounts are not merged (the detail says so).
    - EPS basis: build_financials.resolve_eps_basis on the SEC periods (stored) against the Yahoo periods (new).
      k != 1 rescales the SEC EPS (x k) and share counts (/ k) and writes adrRatio. Unresolved, or the SEC side has
      no EPS to compare with, leaves Yahoo's EPS and share counts out. The Yahoo file's own adrRatio is not carried:
      until SEC EPS are there it only compares Yahoo with Yahoo, which says nothing about the ADR ratio.
    - Periods: build_financials.merge_section (SEC non-null values first, Yahoo fills nulls and adds newer
      periods). Split events, revisions and the Yahoo-only keys (SEC has none) are carried from the Yahoo file;
      checkedAt stays the Yahoo check date, since build_financials schedules its refresh by it.
    - Quality: the merge's flags (revision kinds, capex-sign, split-adjusted, adr-eps-rescaled), the SEC codes of
      both sides, then build_financials.quality(), which recomputes the codes derived from the periods (short
      history, missing fields, quarter/annual mismatch) from the merged file instead of copying either side's,
      and the coverage gate of sec_ifrs.
    """
    today_iso = now.date().isoformat()
    yahoo = read_sections(previous)
    sec_stored = read_sections(sec)
    checked = previous["checkedAt"] if parse_day(previous.get("checkedAt")) else today_iso
    sec_grade = sec.get("quality") if isinstance(sec.get("quality"), dict) else {}
    previous_grade = previous.get("quality") if isinstance(previous.get("quality"), dict) else {}
    carried_codes = set(previous_grade.get("issues") or []) | set(sec_grade.get("issues") or [])
    counts = {"annual": len(sec["annual"]["end"]), "quarterly": len(sec["quarterly"]["end"])}
    info = {"status": "upgraded", "epsBasis": None, "adrRatio": None, "detail": None, "counts": counts,
            "level": None, "splitAdjusted": False, "shareJump": False, "chart": None, "chartError": None}
    if yahoo["currency"] and sec["currency"] != yahoo["currency"]:
        if previous.get("currencyHistory"):
            info.update(status="no-sec-data", detail="SEC history is not in the confirmed active currency")
            return None, info
        document = dict(sec)
        grade = dict(sec_grade)
        grade["issues"] = list(sec_grade.get("issues") or [])
        if "currency-changed" not in grade["issues"]:
            grade["issues"].append("currency-changed")
        document["quality"] = grade
        document["checkedAt"] = checked
        info.update(status="currency-changed", level=grade.get("level"),
                    detail=f"SEC reports in {sec['currency']}, the Yahoo file in {yahoo['currency']}: Yahoo amounts "
                           "not merged, SEC document kept")
        return document, info

    stored = {"annual": sec_stored["annual"], "quarterly": sec_stored["quarterly"]}
    new = {"annual": dedupe(yahoo["annual"]), "quarterly": dedupe(yahoo["quarterly"])}
    # None (no SEC EPS at all): every EPS of the result comes from Yahoo, one basis, so they are merged
    eps_state, ratio, reason, new = resolve_eps_basis(stored, new, today_iso)
    info.update(epsBasis=eps_state, adrRatio=ratio, detail=_eps_detail(eps_state, ratio, reason))

    renamed = {"annual": {}, "quarterly": {}}
    annual, revised_a = merge_section(stored["annual"], new["annual"], "annual", today_iso, renamed["annual"])
    quarterly, revised_q = merge_section(
        stored["quarterly"], new["quarterly"], "quarterly", today_iso, renamed["quarterly"]
    )

    events = yahoo["events"]
    adjusted = adjust_splits([annual, quarterly], events)
    if fetch_splits is not None and share_jump([annual, quarterly]):
        try:
            fetched = parse_splits(fetch_splits())
        except Exception as error:  # noqa: BLE001 - leave the merged data as it is
            info["chart"], info["chartError"] = "failed", str(error)
        else:
            info["chart"] = "fetched"
            events = merge_events(events, fetched)
            adjusted = adjust_splits([annual, quarterly], events) or adjusted
    adjusted = repair_split_eps([annual, quarterly], events) > 0 or adjusted
    adjusted = adjusted or yahoo["adjusted"]
    info["shareJump"] = share_jump([annual, quarterly])
    info["splitAdjusted"] = adjusted

    end_month = fy_end_month([p["end"] for p in annual]) or 12
    eligible_ends = fiscal_label_eligible_ends(annual, quarterly)
    assign_fiscal_labels(
        annual, quarterly, fallback_end_month=end_month, eligible_quarter_ends=eligible_ends,
    )

    revisions = merge_revisions(yahoo["revisions"], revised_a + revised_q, annual, quarterly, renamed)
    flags = {item["kind"] for item in revisions}
    if previous.get("currencyHistory"):
        flags.add("currency-changed")
    if "capex-sign" in carried_codes:
        flags.add("capex-sign")
    if adjusted:
        flags.add("split-adjusted")
    factor = ratio["epsFactor"] if ratio is not None else None
    if factor not in (None, 1):
        flags.add("adr-eps-rescaled")
    if ratio is not None and ratio.get("basis") == "Yahoo":
        flags.add("eps-yahoo-only")
    grade = quality(annual, quarterly, flags, True)
    grade["issues"] += sorted(
        code for code in SEC_FOREIGN_ISSUES if code in carried_codes and code not in grade["issues"])
    sec_ifrs.apply_gate(grade, annual)
    if revisions:
        grade["revisions"] = revisions

    def extras(name):
        merged = dict(sec_stored["extras"][name])
        for key_name, value in yahoo["extras"][name].items():
            merged.setdefault(key_name, value)
        return merged

    import build_financials as fin
    fin.preserve_backfill_quality(previous, grade, annual)
    document = {
        "version": VERSION,
        "symbol": key,
        "market": "US",
        "currency": sec["currency"],
        "foreignReporter": True,
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "checkedAt": checked,
        "source": sec["source"],
        "fyEndMonth": end_month,
        "annual": write_section(annual, extras("annual"), False),
        "quarterly": write_section(quarterly, extras("quarterly"), True),
        "split": {"adjusted": adjusted, "events": events},
        "quality": grade,
    }
    for name, value in sec_stored["other"].items():
        document.setdefault(name, value)
    for name, value in yahoo["other"].items():
        if name != "adrRatio":
            document.setdefault(name, value)
    if ratio is not None:
        document["adrRatio"] = ratio
    info.update(counts={"annual": len(annual), "quarterly": len(quarterly)}, level=grade["level"])
    return document, info
