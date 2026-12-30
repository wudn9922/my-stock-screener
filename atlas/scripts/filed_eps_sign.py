"""Verify a loss sign, never infer or replace an EPS amount. All checks are local to one SEC accession."""

from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from math import prod
import re

from sec_client import FetchError
from financial_basis_evidence import (
    BASIC,
    BOTH,
    COMMON,
    EPS,
    NET,
    SH,
    day,
    finite,
    groups,
    same,
)

KIND = "filed-loss-sign"
FIELD = "epsDiluted"
# Public immutable footnotes that companyfacts omits (dimensions) or tags as unsigned earnings.
# These are discovery URLs, NOT a table of corrections. Each original must be read and corroborated.
FILINGS = {
    "0001104659-26-031621": ("1533998", "drio-20251231x10k.htm"),
    "0001193125-26-115922": ("1800315", "dmra-20251231.htm"),
}


def at(seq, i):
    return seq[i] if isinstance(seq, list) and i < len(seq) else None


def cells(doc):
    if doc.get("market") != "US":
        return
    for kind in ("annual", "quarterly"):
        b = doc.get(kind) or {}
        cols = b.get("values") or {}
        for i, end in enumerate(b.get("end") or []):
            eps, net, shares = (at(cols.get(key), i) for key in (FIELD, "netIncome", "dilutedShares"))
            if finite(eps) and finite(net) and eps > 0 > net:
                yield kind, i, end, at(b.get("secEnd"), i) or end, eps, net, shares


def filing_url(cik, accession, name=""):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{name}"


def notes_from_html(body, accn, cik, name):
    """Read explicit common-class facts or an expressly labelled *common loss used in EPS*.
    Ignore comparatives in other contexts, mixed segments, currency/scale/issuer mismatches and conflicting numbers.
    No HTML is rendered; notes are reconstructed from signed inline facts in the original filing."""
    from filed_eps_xbrl import extract

    return extract(body, accn, cik, filing_url(cik, accn, name))


def verified(raw, numerator, shares):
    # Use the precision of the filed EPS (never a tolerance wider than half a cent).
    if not all(finite(n) for n in (raw, numerator, shares)) or not raw or shares <= 0 or numerator >= 0:
        return False
    places = min(-2, Decimal(str(abs(raw))).normalize().as_tuple().exponent)
    return abs(abs(raw) + numerator / shares) <= 0.5 * 10**places + 1e-10


def decide(cell, refs, split, notes, pending=None):
    kind, _, _, end, eps, net, shares = cell
    if shares is not None and (not finite(shares) or shares <= 0):
        return "invalid-stored-share-count", None
    if not day(end):
        return "unverified-fiscal-end", None
    span = (350, 380) if kind == "annual" else (80, 102)
    period = [
        g
        for g in refs
        if g["end"] == end
        and span[0] <= (day(end) - day(g["start"])).days + 1 <= span[1]
        and g["form"] in (("10-K", "10-K/A") if kind == "annual" else ("10-K", "10-K/A", "10-Q", "10-Q/A"))
    ]
    if not period or len({g["start"] for g in period}) != 1:
        return "no-unambiguous-sec-duration", None
    events = split.get("events") or []
    if not all(isinstance(x, list) and len(x) == 2 and day(x[0]) and finite(x[1]) and x[1] > 0 for x in events):
        return "split-basis-pending", None
    reasons, proofs, signed, matched = set(), [], [], []
    positive_allocation, positive_eps = False, False
    for g in sorted(period, key=lambda g: (g["filed"], g["accession"]), reverse=True):
        v, acc = g["values"], g["accession"]
        raw, sh = v.get(EPS, v.get(BOTH)), v[SH]
        factors = {1.0}
        later = [r for d, r in events if g["filed"] < d]
        if split.get("adjusted") is True:
            factors.add(prod(later))
        # If Atlas has no share count, require no subsequent split and exactly the same filed EPS magnitude.
        factor = next(
            (
                f
                for f in factors
                if f > 0
                and sh > 0
                and same(abs(raw) / f, eps)
                and (same(sh * f, shares) or shares is None and f == 1 and not later)
            ),
            None,
        )
        if factor is None:
            reasons.add("eps-or-weighted-share-basis-mismatch")
            continue
        if EPS in v and BOTH in v and not same(v[EPS], v[BOTH]):
            return "conflicting-filed-eps", None
        common = [(t, v[t]) for t in COMMON if t in v and (t == COMMON[0] or same(v.get(BASIC, v.get(BOTH)), raw))]
        # A negative filed EPS with unsigned common-income tags is not evidence of a PROFIT.
        # Conversely a signed positive EPS with a positive common numerator protects minority/preferred allocations
        # even if the stored consolidated net income does not correspond to a SEC standard tag (AKR).
        if raw > 0 and any(n > 0 for _, n in common):
            positive_allocation = True
        if not any(same(v.get(t), net) for t in NET):
            reasons.add("stored-income-not-in-filing")
            continue
        positive_eps |= raw > 0
        matched.append((g["filed"], acc, g["cik"]))
        common_receipt = dict(
            accession=acc,
            filed=g["filed"],
            start=g["start"],
            secEnd=end,
            cik=g["cik"],
            storedNetIncome=net,
            storedShares=shares,
            splitFactor=factor,
        )
        for n in notes.get(acc, ()):
            if (
                n["cik"] != g["cik"]
                or n["start"] != g["start"]
                or n["end"] != end
                or n.get("accession") != acc
                or not same(abs(n["eps"]), abs(raw))
                or not same(n["shares"], sh)
            ):
                continue
            if n["eps"] < 0 and verified(raw, n["numerator"], sh):
                proofs.append(
                    {**common_receipt, **{k: n[k] for k in ("url", "context", "mode", "numerator", "shares", "eps")}}
                )
        for tag, n in common:
            if verified(raw, n, sh):
                proofs.append(
                    {
                        **common_receipt,
                        "url": filing_url(g["cik"], acc),
                        "mode": tag,
                        "numerator": n,
                        "shares": sh,
                        "eps": raw,
                    }
                )
        # With no separately tagged common numerator, require the actual filed diluted EPS to be NEGATIVE,
        # and verify it against this same accession and share count. Never infer its sign from income alone.
        if raw < 0 and verified(raw, net, sh):
            signed.append(
                {
                    **common_receipt,
                    "url": filing_url(g["cik"], acc),
                    "mode": "signed-diluted-EPS",
                    "numerator": net,
                    "shares": sh,
                    "eps": raw,
                }
            )
        reasons.add("no-verified-common-loss-numerator")
    if positive_allocation:
        return ("conflicting-common-allocation" if proofs or signed else "positive-common-allocation"), None
    if proofs:
        return "verified-common-loss", proofs[0]
    if signed and not positive_eps:
        return "verified-common-loss", signed[0]
    if matched and pending is not None:
        filed, acc, cik = min(matched)
        pending[acc] = (cik, filed)
    for why in (
        "no-verified-common-loss-numerator",
        "stored-income-not-in-filing",
        "eps-or-weighted-share-basis-mismatch",
    ):
        if why in reasons:
            return why, None
    return "no-unambiguous-sec-duration", None


def inspect(doc, cik, facts, seen, notes=None, shared=False, pending=None):
    """Return (updated document | None, one decision per candidate); a positive EPS alone never proves a profit/loss."""
    rows = list(cells(doc))
    if not rows:
        return None, []
    q = (doc.get("quality") or {}).get("issues") or []
    unsupported = (
        "foreign-currency-or-adr"
        if doc.get("currency") != "USD"
        or doc.get("currencyHistory")
        or doc.get("adrRatio")
        or doc.get("foreignReporter")
        or "foreign-filer" in q
        else "multiple-listed-classes"
        if shared
        else "split-basis-pending"
        if "split-check-pending" in q
        else "missing-sec-issuer"
        if not cik or not facts or str(facts.get("cik")).lstrip("0") != str(cik).lstrip("0")
        else None
    )
    refs = defaultdict(list)
    if not unsupported:
        for r in groups(facts, "USD", seen, ends={row[3] for row in rows}):
            refs[r["end"]].append(r)
    updated, decisions = None, []
    for cell in rows:
        kind, i, end, filed_end, eps, _, _ = cell
        why, proof = (
            (unsupported, None)
            if unsupported
            else decide(cell, refs[filed_end], doc.get("split") or {}, notes or {}, pending)
        )
        decisions.append({"period": kind, "end": end, "old": eps, "reason": why})
        if not proof:
            continue
        proof["symbol"] = doc.get("symbol")
        if updated is None:
            updated = deepcopy(doc)
        # The ONLY value assigned is the exact original EPS with its sign restored. The quotient is never assigned.
        updated[kind]["values"][FIELD][i] = -eps
        rr = updated.setdefault("quality", {}).setdefault("revisions", [])
        if not any(
            (r.get("kind"), r.get("period"), r.get("end"), r.get("old"), r.get("new")) == (KIND, kind, end, eps, -eps)
            and r.get("evidence") == proof
            for r in rr
        ):
            rr.append(
                {
                    "kind": KIND,
                    "period": kind,
                    "end": end,
                    "field": FIELD,
                    "old": eps,
                    "new": -eps,
                    "seen": seen,
                    "evidence": proof,
                }
            )
    return updated, decisions


def audit_files(out, ciks, archive, now, notes, *, write=None, pending=None):
    """Scan every stored US document (not just today's universe/refresh cohort); no network or data writes in replay."""
    import json

    counts = Counter(ciks.values())
    report = {}
    for path in sorted(out.glob("*.json")):
        if "." in path.stem and path.stem.endswith((".TWO", ".TW")):
            continue
        doc = json.loads(path.read_bytes())
        if not isinstance(doc, dict) or not next(cells(doc), None):
            continue
        sym = doc.get("symbol")
        if not isinstance(sym, str) or sym != path.stem:
            continue
        cik = ciks.get(sym)
        facts = archive.company_facts(cik) if cik else None
        updated, rows = inspect(
            doc,
            cik,
            facts,
            now.date().isoformat(),
            notes,
            shared=counts[cik] > 1,
            pending=pending,
        )
        report[sym] = rows
        if updated and write:
            updated["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            write(str(path), updated)
    return report


def primary_name(index, cik, acc):
    # SEC filing index: document name, then form. Never follow an arbitrary URL in EDGAR content.
    from html import unescape

    base = filing_url(cik, acc).removeprefix("https://www.sec.gov")
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", index, re.I | re.S):
        cols = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
        if len(cols) < 4 or re.sub("<[^>]+>", "", cols[3]).strip() not in (
            "10-K",
            "10-Q",
            "10-K/A",
            "10-Q/A",
        ):
            continue
        for href in re.findall(r"""href=["']([^"']+)["']""", cols[2], re.I):
            path = unescape(href).removeprefix("/ix?doc=").removeprefix("/ixviewer/doc/action?doc=")
            if path.startswith(base) and re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", path[len(base) :], re.I):
                return path[len(base) :]
    return None


def load_notes(fetch, cache, pending=None):
    """Two previously unchecked primary filings per natural run, SEC only.
    Seed with the two verified omitted footnotes; other matching accession URLs are discovered by the same gate.
    An inaccessible/malformed document is not negative evidence. On a failure stop all requests for this run."""
    todo = dict(FILINGS)
    for acc, (cik, _) in sorted((pending or {}).items(), key=lambda r: (r[1][1], r[0]), reverse=True):
        if re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc) and str(cik).isascii() and str(cik).isdigit():
            todo.setdefault(acc, (cik, None))
    attempts = cache.setdefault("_attempts", {})
    checked = 0
    for acc in sorted(todo, key=lambda k: attempts.get(k, 0)):
        cik, name = todo[acc]
        if acc in cache or checked >= 2:
            continue
        checked += 1
        attempts[acc] = 1 + max(attempts.values(), default=0)
        try:
            if not name:
                name = primary_name(fetch(filing_url(cik, acc, f"{acc}-index.htm")), cik, acc)
                if not name:
                    continue
            body = fetch(filing_url(cik, acc, name))
            if "<ix:nonfraction" not in body.lower() or len(body) > 15_000_000:
                continue
            cache[acc] = notes_from_html(body, acc, cik, name)
        except (FetchError, OSError, RuntimeError, ValueError):
            break
    return {acc: rows for acc, rows in cache.items() if isinstance(rows, list) and rows}


def restore_document(doc, seen):
    """A normal refresh can return the unsigned source again before the archive pass. Never guess offline.
    Only replay an earlier verified revision tied to exactly this unchanged source and share basis."""
    if (
        doc.get("market") != "US"
        or doc.get("currency") != "USD"
        or doc.get("foreignReporter")
        or doc.get("adrRatio")
        or doc.get("currencyHistory")
        or "split-check-pending" in ((doc.get("quality") or {}).get("issues") or [])
    ):
        return None
    fixed = None
    for kind, i, end, sec_end, eps, net, shares in cells(doc):
        for rev in reversed((doc.get("quality") or {}).get("revisions") or []):
            if (
                rev.get("kind"),
                rev.get("period"),
                rev.get("end"),
                rev.get("field"),
                rev.get("old"),
                rev.get("new"),
            ) != (KIND, kind, end, FIELD, eps, -eps):
                continue
            p = rev.get("evidence") or {}
            f = p.get("splitFactor")
            acc, cik = str(p.get("accession") or ""), str(p.get("cik") or "")
            if (
                p.get("symbol") != doc.get("symbol")
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc)
                or not re.fullmatch(r"\d{10}", cik)
                or not str(p.get("url") or "").startswith(filing_url(cik, acc))
                or not all(day(x) for x in (p.get("start"), sec_end, p.get("filed"), seen))
                or not p["start"] < sec_end <= p["filed"] <= seen
            ):
                continue
            if (
                not finite(f)
                or f <= 0
                or not finite(p.get("eps"))
                or not finite(p.get("shares"))
                or sec_end != p.get("secEnd")
                or not same(p.get("storedNetIncome"), net)
                or not same(abs(p["eps"]) / f, eps)
                or not same(f * p["shares"], shares)
                or not verified(p["eps"], p.get("numerator"), p["shares"])
            ):
                continue
            if fixed is None:
                fixed = deepcopy(doc)
            fixed[kind]["values"][FIELD][i] = -eps
            break
    return fixed


def retain_previous_revisions(previous, incoming):
    """Do not undo historical published corrections when a refresh repeats precisely its rejected source value.
    This is NOT new sign evidence. Only carry a value already present in this exact cell; a changed income, share
    count, filing, split basis, fiscal end, or negative/positive pair is left for the independent SEC pass.
    Older receipts omitted the basic EPS when it changed identically, so check both old AND new cell pairs."""
    if (
        not previous
        or not incoming
        or previous.get("market") != "US"
        or incoming.get("market") != "US"
        or any(
            previous.get(k) != incoming.get(k)
            for k in ("symbol", "currency", "foreignReporter", "adrRatio", "currencyHistory")
        )
        or previous.get("currency") != "USD"
        or previous.get("foreignReporter")
        or previous.get("adrRatio")
        or (previous.get("split") or {}).get("events", []) != (incoming.get("split") or {}).get("events", [])
        or bool((previous.get("split") or {}).get("adjusted")) != bool((incoming.get("split") or {}).get("adjusted"))
    ):
        return incoming
    fixed = None
    for r in (previous.get("quality") or {}).get("revisions") or []:
        kind, field, end = r.get("period"), r.get("field"), r.get("end")
        if r.get("kind") != "sign-corrected" or kind not in ("annual", "quarterly") or field not in (FIELD, "epsBasic"):
            continue
        before, after = previous.get(kind) or {}, incoming.get(kind) or {}
        old_ends, new_ends = before.get("end") or [], after.get("end") or []
        if end not in old_ends or end not in new_ends or old_ends.count(end) != 1 or new_ends.count(end) != 1:
            continue
        a, b = old_ends.index(end), new_ends.index(end)
        if any(
            at(before.get(k), a) != at(after.get(k), b) for k in ("secEnd", "epsFiling", "secFilingBasis", "epsClass")
        ):
            continue
        old, new = before.get("values") or {}, after.get("values") or {}
        ni = at(old.get("netIncome"), a)
        if (
            not finite(ni)
            or ni >= 0
            or not same(ni, at(new.get("netIncome"), b))
            or at(old.get("dilutedShares"), a) != at(new.get("dilutedShares"), b)
        ):
            continue
        if not same(at(old.get(field), a), r.get("new")) or not same(at(new.get(field), b), r.get("old")):
            continue
        if fixed is None:
            fixed = deepcopy(incoming)
        fixed[kind]["values"][field][b] = at(old.get(field), a)
        if (
            field == FIELD
            and same(at(old.get("epsBasic"), a), r.get("new"))
            and same(at(new.get("epsBasic"), b), r.get("old"))
        ):
            fixed[kind]["values"]["epsBasic"][b] = at(old.get("epsBasic"), a)
    return fixed or incoming
