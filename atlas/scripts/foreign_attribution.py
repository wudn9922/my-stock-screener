"""Compare attribution inside ONE consolidated SEC statement. Never derive a parent income or EPS."""
from math import isclose

KIND = "foreign-statement-attribution"
TOTAL = "ProfitLoss"
PARENT = {"ifrs-full": "ProfitLossAttributableToOwnersOfParent", "us-gaap": "NetIncomeLoss"}
MINORITY = {"ifrs-full": "ProfitLossAttributableToNoncontrollingInterests",
            "us-gaap": "NetIncomeLossAttributableToNoncontrollingInterest"}
COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"
PRODUCT = {"ifrs-full": "RevenueFromSaleOfGoods", "us-gaap": "SalesRevenueGoodsNet"}
REVENUE = {"ifrs-full": "Revenue", "us-gaap": "Revenues"}


def concepts(taxonomy):
    return (TOTAL, PARENT[taxonomy], MINORITY[taxonomy], COMMON, PRODUCT[taxonomy], REVENUE[taxonomy])


def income(row, held, taxonomy):
    """Returns a *filed* number, or a reason to retain. An EPS numerator is not the parent concept."""
    if held is None or row.get(TOTAL) != held:
        return None, "no-cofiled-matching-total"
    parent, nci, common = row.get(PARENT[taxonomy]), row.get(MINORITY[taxonomy]), row.get(COMMON)
    tag = PARENT[taxonomy]
    if parent is None:
        # Does not fill from subtraction. The explicitly disclosed common amount may represent the
        # parent ONLY when the same statement proves they are numerically identical (no residual).
        if taxonomy != "us-gaap" or common is None or nci is None or common + nci != held:
            return None, "no-proven-parent-not-an-eps-numerator"
        parent, tag = common, COMMON
    if parent == held or nci == 0:
        return None, "no-minority-difference"
    if not parent or not held or parent * held < 0 or max(abs(parent), abs(held)) >= min(abs(parent), abs(held)) * 1000:
        return None, "sign-or-scale-needs-primary-statement"
    if nci is not None and not isclose(parent + nci, held, abs_tol=1e-6, rel_tol=1e-12):
        return None, "contradictory-minority-allocation"
    return (parent, tag), "cofiled-parent-attribution"


def revenue(row, held, taxonomy):
    """Component vs top-line; omit ambiguous contexts and never extrapolate from product sales."""
    total = row.get(REVENUE[taxonomy])
    if (held is None or row.get(PRODUCT[taxonomy]) != held or
            total is None or not 0 < held < total):
        return None, "no-cofiled-product-and-total"
    return (total, REVENUE[taxonomy]), "cofiled-product-vs-total"
