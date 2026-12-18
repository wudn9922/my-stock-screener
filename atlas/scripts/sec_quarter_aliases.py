"""Only combine cross-source quarterly labels with a matching filing basis."""
from calendar import monthrange
from datetime import date

# The two dates differ by more than seven days. These exceptions identify one
# specific reported quarter, not a relaxed window for other dates or issuers.
CURATED = {
    ("DPZ", "2026-09-06", "2026-09-30"): (
        2026, 3, 1185598000, 152179000, 4.60,
        "https://www.sec.gov/Archives/edgar/data/1286681/000128668126000040/dpz-20260906.htm",
    ),
    ("PEP", "2026-09-05", "2026-09-30"): (
        2026, 3, 25274000000, 3048000000, 2.23,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747626000048/pep-20260905.htm",
    ),
}


def alias_evidence(symbol, official, vendor, official_label, vendor_label=None):
    """The caller supplies the fiscal label of a filed, standalone quarterly row."""
    extra = official["extra"]
    actual = extra.get("secEnd") or official["end"]
    vendor_end = vendor["end"]
    if (official["src"] != "sec" or vendor["src"] != "yahoo"
            or any(value is not None and value != {} for value in vendor["extra"].values())
            or official_label[1] not in (1, 2, 3, 4)
            or not isinstance(official_label[0], int)
            or (vendor_label is not None and vendor_label != official_label)
            or extra.get("secKeepAsReported")):
        return None
    receipt = extra.get("epsFiling")
    if receipt is not None:
        try:
            duration = (date.fromisoformat(actual) - date.fromisoformat(receipt["start"])).days + 1
            if receipt.get("end") != actual or receipt.get("form") not in {"10-Q", "10-Q/A", "10-K", "10-K/A"}:
                return None
        except (AttributeError, TypeError, KeyError, ValueError):
            return None
        if not 75 <= duration <= 120:
            return None
    filed = official["values"]
    supplied = vendor["values"]
    fields = ("revenue", "netIncome")
    if any(not filed.get(key) or supplied.get(key) != filed[key] for key in fields):
        return None
    a, v = (date.fromisoformat(x) for x in (actual, vendor_end))
    if v.day != monthrange(v.year, v.month)[1] or a == v:
        return None  # Exact dates use ordinary row merge, not an inferred alias.
    if abs((a - v).days) <= 7:
        # Matching duration/basis, at most a week apart; Yahoo's EPS is not
        # evidence of a standalone quarter and must not be indexed in its place.
        return "same-quarter-flow"
    reviewed = CURATED.get((symbol, actual, vendor_end))
    if reviewed and (*official_label, *[filed[k] for k in fields], filed.get("epsDiluted")) == reviewed[:5]:
        return reviewed[-1]
    return None


def without_yahoo_aliases(symbol, official_rows, official_labels, vendor_rows):
    """Suppress only uniquely supported aliases, without copying any Yahoo EPS."""
    for vendor in vendor_rows:
        matches = [
            row for row in official_rows
            if alias_evidence(symbol, row, vendor, official_labels.get(row["end"], (None, None)))
        ]
        if len(matches) != 1:
            yield vendor
