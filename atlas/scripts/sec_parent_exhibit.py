"""Read Q4 parent profit directly from an Item 2.02 exhibit, not an annual minus YTD difference."""
import calendar
from functools import lru_cache
import re

from financial_basis_evidence import ACC, day
from sec_client import FetchError
from sec_parent_income import matches


def _number(cell):
    text = cell.removeprefix("$").replace(",", "")
    if re.fullmatch(r"\([0-9.]+\)", text):
        text = "-" + text[1:-1]
    return float(text) if re.fullmatch(r"-?\d+(\.\d+)?", text) else None


def _statement(table, end, annual_total, annual_parent, old):
    """Accept only a dated current-Q4 column with explicit units or an exact annual anchor."""
    rows = [[c.strip() for c in row if c.strip() not in ("", "$")] for row in table]
    rows = [row for row in rows if row]
    date = day(end)
    if not date:
        return None
    year, prior = str(date.year), str(date.year - 1)
    header = " ".join(" ".join(row) for row in rows[:7]).lower()
    month = calendar.month_name[date.month].lower()
    if "non-gaap" in header or "adjusted" in header:
        return None
    heading = re.search(r"(?:three months|quarter) ended", header)
    if not heading:
        return None
    stamp = f"{month} {date.day},"
    dates = date.strftime("%m/%d/%Y")
    if ([year, prior, year, prior] in rows[:7] and header.count(stamp) == 2
            and re.search(r"(?:years?|twelve months) ended", header[heading.end():])):
        width, annual = 4, 3
    elif any(len(r) == 7 and r[0] == r[5] == dates for r in rows[:7]) and re.search(
            r"(?:year|twelve months) ended", header[heading.end():]):
        width, annual = 7, 6
    elif (stamp in header and [year, "%", prior, "%", "Change"] in rows[:7]
          and "dollars in millions" in header and "year" not in header):
        width, annual = 2, None
    else:
        return None
    lines, components = {}, {}
    section = subtotal = share_unit = None
    for row in rows:
        label = row[0].lower().replace("-", " ")
        if any(word in label for word in ("continuing operations", "discontinued operations", "adjusted", "non gaap")):
            continue
        if len(row) == 1:
            if section == "eps" and label in ("basic", "diluted"):
                subtotal = label + "eps"
                continue
            section = "shares" if "weighted average" in label else "eps" if re.search(r"per (common )?share", label) else None
            if section == "shares" and "in thousands" in label:
                share_unit = 1000
            subtotal = None
            continue
        # Some statements show EPS from continuing and discontinued operations followed by
        # an unlabelled total. Only the explicit total in the Basic/Diluted section qualifies.
        if subtotal and len(row) == width and all(_number(c) is not None for c in row):
            if subtotal in lines:
                return None
            lines[subtotal] = [_number(row[0])] if not annual else [_number(row[0]), _number(row[annual - 1])]
            subtotal = None
            continue
        if len(row) != width + 1:
            continue
        key = None
        if label in ("net income", "net (loss) income", "net loss", "net income (loss)",
                     "net income including noncontrolling interests"):
            key = "total"
        elif "noncontrolling" in label or "non controlling" in label:
            if row[1] != "—" and "net " in label:
                if label in components:
                    return None
                components[label] = [_number(row[i]) for i in ([1, annual] if annual else [1])]
        elif (re.match(r"net (?:income|\(loss\) income|loss|income \(loss\)) (?:attributable|available) to ", label)
              and "per share" not in label and "preferred" not in label):
            key = "parent"
        for basis in ("basic", "diluted"):
            if label == basis and section:
                key = basis + section
            elif basis in label and "weighted average" in label and "share" in label:
                key = basis + "shares"
            elif basis in label and "net income" in label and "per share" in label:
                key = basis + "eps"
        if key:
            values = [_number(row[i]) for i in ([1, annual] if annual else [1])]
            if key in lines and lines[key] != values:
                return None
            lines[key] = values
    # Filers can itemize several outside interests. Their sum only verifies the printed parent line.
    if not components or any(None in values for values in components.values()):
        return None
    totals = [v for k, v in components.items() if k.startswith("total ")]
    details = [v for k, v in components.items() if not k.startswith("total ")]
    if len(totals) > 1:
        return None
    if details:
        lines["minority"] = list(map(sum, zip(*details, strict=True)))
        if totals and totals[0] != lines["minority"]:
            return None
    else:
        lines["minority"] = totals[0]
    if any(k not in lines or None in lines[k] for k in ("total", "parent", "minority")):
        return None
    if any(abs(t - p) != abs(m) for t, p, m in zip(lines["total"], lines["parent"], lines["minority"], strict=True)):
        return None
    stated = 1_000_000 if "in millions" in header else 1000 if "in thousands" in header else None
    for scale in ((stated,) if stated else (1, 1000, 1_000_000)):
        total, value = lines["total"][0] * scale, lines["parent"][0] * scale
        if total != old or value == old:
            continue
        if annual and (lines["total"][1] * scale != annual_total or lines["parent"][1] * scale != annual_parent):
            continue
        for basis in ("basic", "diluted"):
            eps, shares = lines.get(basis + "eps"), lines.get(basis + "shares")
            if not eps or not shares or None in eps or None in shares:
                continue
            if not annual and not share_unit:
                continue
            for unit in ((share_unit,) if share_unit else (1, 1000, 1000000)):
                if (matches(value, eps[0], shares[0] * unit) and not matches(total, eps[0], shares[0] * unit)
                        and (not annual or matches(annual_parent, eps[1], shares[1] * unit))):
                    return dict(new=value, eps=eps[0], shares=shares[0] * unit, basis=basis,
                                concept="EX-99 net income attributable to parent")
    return None


def extract(text, end, annual_total, annual_parent, old):
    from backfill_q4_eps_8k import tables_of

    candidates = [found for table in tables_of(text)
                  if (found := _statement(table, end, annual_total, annual_parent, old))]
    return candidates[0] if len(candidates) == 1 else None


def reader(client, cik, today, available):
    """A lazy reader, used only for a proven consolidated Q4. Respect the rotation's request budget."""
    from backfill_q4_eps_8k import index_exhibits

    @lru_cache(maxsize=1)
    def recent():
        data = client.get_json(f"https://data.sec.gov/submissions/CIK{cik}.json", allow_404=True)
        if not data or str(data.get("cik")).zfill(10) != cik:
            return {}
        return data["filings"]["recent"]

    def read(end, annual_total, annual_parent, old):
        try:
            if not available():
                return None
            data = recent()
            found = []
            for i, accn in enumerate(data.get("accessionNumber", [])):
                filed = data["filingDate"][i]
                if (not ACC.fullmatch(accn) or data["form"][i] != "8-K" or "2.02" not in data["items"][i].split(",")
                        or not day(filed) or filed > today or not 10 <= (day(filed) - day(end)).days <= 100):
                    continue
                url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/"
                if not available():
                    return None
                names = index_exhibits(client.get_html(url + accn + "-index.html"), r"EX-99(?:\.1)?")
                if len(names) != 1 or not available():
                    continue
                change = extract(client.get_html(url + names[0]), end, annual_total, annual_parent, old)
                if change:
                    found.append(dict(change, accession=accn, filed=filed, url=url + names[0]))
            return found[0] if len(found) == 1 else None
        except FetchError as error:
            if error.status in (403, 429):
                raise
        except (KeyError, ValueError, TypeError, IndexError):
            return None
        return None

    return read
