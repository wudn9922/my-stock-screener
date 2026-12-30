"""Reconcile TW annual alerts as one annual + four-quarter income statement.

t163sb04 is YTD. A difference of two filings need not be the reported single
quarter. In particular a merger can change the first quarter retrospectively.
Never infer a changed quarter (especially its EPS) by subtraction.
"""
import re
from math import isfinite

import build_fundamentals_tw as tw
import tw_statement_gaps as gaps

FIELDS = ("revenue", "netIncome", "epsBasic")
SUM = "recompute from audited single quarters"
RESTATED = "MOPS restated comparative confirmed by single quarter and YTD"
REPORT = "https://mopsov.twse.com.tw/mops/web/ajax_t164sb04"


def conflict(values, row):
    """Same materiality as tw-official. This only selects candidates, never proves a revision."""
    if not row or row[3] & tw.FLAG_OPENAPI:
        return False
    for field, index in (("revenue", 0), ("netIncome", 2)):
        ours = values.get(field)
        if ours is not None and row[index] is not None:
            theirs = row[index] * 1000
            if abs(ours - theirs) > max(5e6, .03 * max(abs(ours), abs(theirs))):
                return True
    return False


def filing(text, code, year, q, *, detailed=False):
    """Read one consolidated t164sb04 table. Map period titles to TWD, parent NI and basic EPS."""
    prefix = f"CO_ID={code}&SYEAR={year}&SSEASON={q}&REPORT_ID="
    individual = detailed and "個別綜合損益表" in text
    identity = prefix + ("A" if individual else "C")
    if (text.count("CO_ID=") != 1 or not any(identity + quote in text for quote in ("'", '"'))
            or not individual and "合併綜合損益表" not in text
            or "單位：新台幣仟元" not in text or tw.detect_block(text)):
        raise ValueError("wrong MOPS filing")
    parser = tw._TableParser()
    parser.feed(text)
    parser.close()
    if not parser.complete:
        raise ValueError("incomplete MOPS filing")
    table, = [t for t in parser.tables if t and t[0][0] == "會計項目"]
    labels = table[0][1:]
    if len(set(labels)) != len(labels) or table[1][1:] != ["金額", "%"] * len(labels):
        raise ValueError("ambiguous MOPS columns")

    def amounts(label, scale, alternatives=()):
        names = {label, *alternatives}
        row, = [r for r in table[2:] if tw.normalise(r[0]).replace("∕", "/").replace("／", "/") in names
                and any(r[1:])]
        if len(row) != 1 + 2 * len(labels):
            raise ValueError("incomplete MOPS row")
        result = []
        for value in row[1::2]:
            if not re.fullmatch(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", value):
                raise ValueError("missing or malformed MOPS amount")
            amount = float(value.replace(",", "")) * scale
            if not isfinite(amount):
                raise ValueError("non-finite MOPS amount")
            result.append(amount)
        return result

    if detailed == "insurance":
        # IFRS 17 insurance SERVICE RESULT is revenue less expenses. It is not revenue.
        line = amounts("保險收入", 1000, ("41101保險收入",))
        if individual:
            parent = amounts("本期淨利(淨損)", 1000, ("本期淨利", "66000本期淨利", "66000本期淨利(淨損)"))
        else:
            parent = amounts("母公司業主(淨利/損)", 1000)
        try:
            op = amounts("營業利益(損失)", 1000, ("營業利益", "61000營業利益", "61000營業利益(損失)"))
        except ValueError:
            op = [None] * len(labels)
        return {label: {"insuranceRevenue": line[i], "netIncome": parent[i], "operatingIncome": op[i],
                        "reportId": "A" if individual else "C"} for i, label in enumerate(labels)}
    revenue = amounts("營業收入合計", 1000)
    parent = amounts("本期淨利(淨損)" if individual else "母公司業主(淨利/損)", 1000)
    eps = amounts("基本每股盈餘", 1)
    if not detailed:
        return dict(zip(labels, zip(revenue, parent, eps, strict=True), strict=True))
    fields = {"revenue": revenue, "netIncome": parent, "epsBasic": eps}
    for field, options in (
        ("costOfRevenue", ("營業成本合計",)),
        ("grossProfit", ("營業毛利(毛損)",)),
        ("operatingIncome", ("營業利益(損失)",)),
        ("pretaxIncome", ("稅前淨利(淨損)", "繼續營業單位稅前淨利(淨損)")),
        ("taxProvision", ("所得稅費用(利益)合計", "所得稅費用(利益)")),
        ("nonOperating", ("營業外收入及支出合計",)),
    ):
        for name in options:
            try:
                fields[field] = amounts(name, 1000)
            except ValueError:
                continue
            break
    return {label: {field: column[i] for field, column in fields.items()}
            | {"reportId": "A" if individual else "C"} for i, label in enumerate(labels)}


def reports(http, directory, deadline, sleep, clock):
    """Offline replay or bounded MOPS reads sharing the statement job's deadline."""
    remaining = 4
    cache = {}

    def read(code, year, q, *, detailed=False):
        nonlocal remaining
        roc = tw.roc_year(year)
        key = code, year, q
        if key in cache:
            text = cache[key]
        elif directory:
            text = (directory / f"{code}-{roc}-{q:02d}.html").read_text(encoding="utf-8")
        else:
            if not http or not remaining or (deadline is not None and deadline - clock() < tw.MOPS_DELAY + 15):
                raise ValueError("comparative unavailable")
            remaining -= 1
            sleep(tw.MOPS_DELAY)
            form = dict(encodeURIComponent="1", step="1", firstin="1", off="1", co_id=code,
                        year=str(roc), season=f"{q:02d}", isnew="false")
            status, body, mime = http.post(REPORT, data=form, headers={"Referer": REPORT.replace("ajax_", "")},
                                           timeout=15)
            if status != 200:
                raise ValueError("MOPS unavailable")
            text = tw.decode(body, mime)
        result = filing(text, code, year, q, detailed=detailed)
        cache[key] = text
        return result
    return read


def total(quarters):
    return tuple(round(sum(column), 4) for column in zip(*quarters, strict=True))


def agrees(quarters, ytd):
    """Money must tie exactly. Published, independently rounded EPS can differ by one cent."""
    for q, stated in enumerate(ytd, 1):
        summed = total(quarters[:q])
        if summed[:2] != stated[:2] or abs(summed[2] - stated[2]) > .010001:
            return False
    return True


def stale_sum(document, ends, annual, quarters, ytd):
    """Replay the recorded error backwards. A mere match with the official year is insufficient."""
    if not agrees(quarters, ytd) or annual[2] != ytd[-1][2]:
        return False
    seen = set()
    for entry in reversed(document.get("sourceCorrections") or []):
        if (not isinstance(entry, dict) or entry.get("period") != "quarterly"
                or entry.get("field") not in FIELDS[:2] or entry.get("end") not in ends[1:]):
            continue
        cell = entry["end"], entry["field"]
        if cell in seen:
            continue
        seen.add(cell)
        if entry.get("source") != "MOPS" or entry.get("reason") != gaps.CUMULATIVE_QUARTER:
            continue
        section = document["quarterly"]
        at = section["end"].index(entry["end"])
        if ((section.get("fieldSrc") or {at: None})[at] or {}).get(entry["field"]) != "mops":
            continue
        q, f = ends.index(entry["end"]), FIELDS.index(entry["field"])
        before = list(total(quarters)[:2])
        before[f] += ytd[q][f] - quarters[q][f]
        if (entry.get("old") == ytd[q][f] and entry.get("new") == quarters[q][f]
                and tuple(before) == annual[:2]):
            return True
    return False


def restatement(code, year, quarters, ytd, read):
    """Original Q1 + actual Q2 do not tie to H1. Require the next year's Q1 comparative."""
    if (quarters[0] != ytd[0] or total(quarters[:2])[:2] == ytd[1][:2]
            or total(quarters[2:])[:2] != tuple(a - b for a, b in zip(ytd[3][:2], ytd[1][:2], strict=True))):
        return None
    roc = tw.roc_year(year)
    half = read(code, year, 2)
    if (half[f"{roc}年第2季"] != quarters[1] or half[f"{roc}年01月01日至{roc}年06月30日"] != ytd[1]):
        return None
    comparative = read(code, year + 1, 1)[f"{roc}年01月01日至{roc}年03月31日"]
    revised = [comparative, *quarters[1:]]
    if comparative[0] >= 0 and agrees(revised, [comparative, *ytd[1:]]):
        return revised
    return None


def apply(document, indices, values, reason, now, evidence):
    # Pin the validated bundle together. write_stock preserves mops fieldSrc on later FinMind refreshes.
    for n, (i, row) in enumerate(zip(indices, values, strict=True)):
        period = "quarterly" if n else "annual"
        section = document[period]
        if reason == RESTATED and not section.get("fieldSrc"):
            section["fieldSrc"] = [None] * len(section["end"])
        sources = dict(section["fieldSrc"][i] or {}) if reason == RESTATED else {}
        for field, value in zip(FIELDS, row, strict=True):
            column = section["values"][field]
            if column[i] != value:
                document.setdefault("sourceCorrections", []).append(dict(
                    period=period, end=section["end"][i], field=field, old=column[i], new=value,
                    seenAt=now.isoformat(), source="MOPS" if reason == RESTATED else "quarterly",
                    reason=reason, evidence=evidence))
                column[i] = value
            if reason == RESTATED:
                sources[field] = "mops"
        if reason == RESTATED:
            section["fieldSrc"][i] = sources


def reconcile(documents, evidence, financial, read, now, log):
    changed = set()
    for code, (symbol, document) in documents.items():
        if symbol in financial or document.get("currency") != "TWD" or document.get("market") != "TW":
            continue
        annual, quarterly = document.get("annual") or {}, document.get("quarterly") or {}
        rows = evidence.rows.get(code, {})
        for end in annual.get("end", [])[-3:]:
            if not end.endswith("-12-31") or annual["end"].count(end) != 1:
                continue
            year = int(end[:4])
            keys = [tw.season_key(year, q) for q in range(1, 5)]
            i = annual["end"].index(end)
            amounts = {f: col[i] for f, col in annual["values"].items() if f in FIELDS}
            if not conflict(amounts, rows.get(keys[-1])):
                continue
            prefix = f"{symbol} {year}"
            if any(key not in evidence.page_day or not evidence.final(key) or key not in rows
                   or rows[key][3] or None in rows[key][:3] for key in keys):
                log(f"{prefix}: held, missing final standard MOPS YTD series")
                continue
            ytd = [(rows[k][0] * 1000, rows[k][2] * 1000, rows[k][1]) for k in keys]
            ends = [tw.quarter_end(year, q).isoformat() for q in range(1, 5)]
            if (any(quarterly.get("end", []).count(e) != 1 for e in ends)
                    or any(day.year == year for day, _ in tw.growth.split_events(document))):
                log(f"{prefix}: held, missing quarters or share split")
                continue
            indices = [i] + [quarterly["end"].index(e) for e in ends]
            stored, has_official = [], False
            for section, at in zip([annual] + [quarterly] * 4, indices, strict=True):
                sources = section.get("fieldSrc") or [None] * len(section["end"])
                if not isinstance(sources, list) or len(sources) != len(section["end"]):
                    break
                origins = sources[at] or {}
                if (not isinstance(origins, dict) or not section.get("src") or section["src"][at] != "finmind"
                        or any(origins.get(f, "finmind") not in ("finmind", "mops") for f in FIELDS)):
                    break
                if any(f not in section["values"] or section["values"][f][at] is None for f in FIELDS):
                    break
                has_official |= any(origins.get(f) == "mops" for f in FIELDS)
                stored.append(tuple(section["values"][f][at] for f in FIELDS))
            if len(stored) != 5:
                log(f"{prefix}: held, incomplete or unsupported financials")
                continue
            old, quarters = stored[0], stored[1:]
            annual_sources = (annual.get("fieldSrc") or {i: None})[i] or {}
            if any(annual_sources.get(f) == "mops" for f in FIELDS):
                continue
            if stale_sum(document, ends, old, quarters, ytd):
                reason, proof = SUM, f"t163sb04 {year}Q1-Q4 + {gaps.CUMULATIVE_QUARTER}"
                target = (*total(quarters)[:2], old[2])
            else:
                # Never silently replace an already sourced official figure.
                if has_official or old[:2] != total(quarters)[:2]:
                    log(f"{prefix}: held, unexplained annual or mixed sources")
                    continue
                try:
                    revised = restatement(code, year, quarters, ytd, read)
                except (OSError, ValueError, KeyError, IndexError) as error:
                    log(f"{prefix}: held, {error}")
                    continue
                if not revised:
                    log(f"{prefix}: held, no consistent restated quarters")
                    continue
                reason, proof = RESTATED, f"t164sb04 {year}Q2 + {year+1}Q1 comparative, t163sb04 {year}Q2-Q4"
                target, quarters = ytd[-1], revised
            apply(document, indices, [target, *quarters], reason, now, proof)
            changed.add(code)
            log(f"{prefix}: {reason} {old} -> {target}")
    log(f"Annual reconciliation: {len(changed)} of {len(documents)} companies")
    return changed
