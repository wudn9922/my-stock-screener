"""Replay a one-session TWSE/TPEx repair when the full Yahoo history omits it.

Never copy a retained price onto a new basis. Re-observe the missing session
and verify its original AND current basis with the four original witnesses.
"""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

if __package__:
    from . import official_tw_quotes as official, repair_kline_archive as repair
else:
    import official_tw_quotes as official
    import repair_kline_archive as repair

ATTR = "twOfficialRetainedSessions"
MAX_MISSING = 2  # a narrow complement, not an alternative history source


class EvidenceError(ValueError):
    """Messages are fixed public diagnostics, never source response or transport text."""


def receipts(root):
    """Index exact, single-row, source-witnessed repairs. Ambiguity fails closed."""
    found = {}
    path = Path(root) / "docs/report/kline-corrections.json"
    if not path.is_file():
        return found
    # This reader also consumes the permanent archive branch's native audit format.
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get('version') == 2 and 'shards' in raw:
        if __package__:
            from .kline_journal import read_path
        else:
            from kline_journal import read_path
        raw = read_path(path)
    for item in raw.get("events", []):
        if not isinstance(item, dict) or not item.get("officialBasis"):
            continue
        symbol, day = item.get("symbol"), item.get("date")
        if not isinstance(symbol, str) or not re.fullmatch(r"[0-9]{4,6}[A-Z]?\.(?:TW|TWO)", symbol):
            continue
        exchange = "tpex" if symbol.endswith(".TWO") else "twse"
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        new = item.get("new") or {}
        if (item.get("reason") != "kline-archive/backfill-year" or item.get("status") != "backfilled"
                or new.get("rowsAdded") != 1 or new.get("path") != f"tw/{symbol}/{day[:4]}.csv"
                or item.get("sourceUrl") not in official.url_candidates(exchange, day)):
            continue
        body = {k: v for k, v in item.items() if k not in {"id", "loggedAt"}}
        if item.get("id") != hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest():
            continue
        key = (symbol, day)
        found[key] = item if key not in found else None
    return found


def scaled(row, factor, normalize):
    with localcontext() as ctx:
        ctx.prec = 50
        return normalize((row[0], *(Decimal(x) * factor for x in row[1:5]), Decimal(row[5]) / factor))


def prove(receipt, old, fresh, raw, normalize):
    """Verify the named exchange observation on both bases, using positive-volume anchors."""
    symbol, day = receipt["symbol"], receipt["date"]
    if len(raw) != 6 or raw[0] != day or not raw[-1] or Decimal(raw[-1]) <= 0:
        raise EvidenceError("Official session lacks a positive observed trade")
    normalize(raw)
    basis = receipt["officialBasis"]
    witnesses = basis["witnesses"]
    dates = [w["date"] for w in witnesses]
    if (len(dates) != 4 or dates != sorted(set(dates)) or not dates[1] < day < dates[2]
            or any(d not in fresh or not fresh[d][5] or int(fresh[d][5]) <= 0 for d in dates)
            or (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days > 21):
        raise EvidenceError("Missing bilateral trading-session witnesses")
    previous, reason = repair.price_factor(witnesses, day)
    if reason or previous != Decimal(basis["factor"]):
        raise EvidenceError("Cannot verify the original exchange price basis")
    updated = [dict(date=d, officialClose=w["officialClose"], archiveClose=fresh[d][4])
               for d, w in zip(dates, witnesses, strict=True)]
    current, reason = repair.price_factor(updated, day)
    if reason:
        raise EvidenceError("Cannot verify the current exchange price basis")
    before, after = scaled(raw, previous, normalize), scaled(raw, current, normalize)
    if old not in (before, after):
        raise EvidenceError("Official source cannot reproduce the retained bar")
    return after, {"date": day, "originalReceiptId": receipt["id"], "sourceUrl": receipt["sourceUrl"],
                   "raw": [str(x) for x in raw], "factor": str(current), "witnesses": updated,
                   "symbol": symbol}


class Source:
    """Only evidence-backed missing rows, at most four daily reports per execution."""
    def __init__(self, root, get_json, time_left):
        self.root = root
        self.get_json = get_json
        self.time_left = time_left
        self.index = None
        self.quotes = {}

    def recover(self, symbol, missing, archived, fresh, normalize):
        if not symbol.endswith((".TW", ".TWO")) or len(missing) > MAX_MISSING:
            return (), ()
        if self.index is None:
            self.index = receipts(self.root)
        if not all(self.index.get((symbol, day)) for day in missing):
            return (), ()
        exchange = "tpex" if symbol.endswith(".TWO") else "twse"
        rows, proofs = [], []
        for day in sorted(missing):
            receipt = self.index[symbol, day]
            key = (exchange, day)
            if key not in self.quotes:
                if len(self.quotes) >= 4 or self.time_left() < 30:
                    raise EvidenceError("Official supplement budget unavailable")
                self.quotes[key] = {}  # fail closed; do not hammer an unavailable market/date
                try:
                    data = self.get_json(receipt["sourceUrl"], timeout=min(20, int(self.time_left()) - 5))
                    self.quotes[key] = official.daily_quotes(data, exchange, day)[0]
                except Exception as exc:
                    raise EvidenceError("Dated exchange report unavailable") from exc
            raw = self.quotes[key].get(symbol)
            if not raw:
                raise EvidenceError("No named positive trade in dated exchange report")
            row, proof = prove(receipt, archived[day], fresh, raw, normalize)
            rows.append(row)
            proofs.append(proof)
        return rows, proofs


def verify_transport(root, symbol, proofs, archived, incoming, normalize):
    """Recheck staged mixed-source rows against the live journal before any write."""
    if not isinstance(proofs, list) or not 1 <= len(proofs) <= MAX_MISSING:
        raise ValueError("Invalid official supplement count")
    source = {r[0]: r for r in incoming}
    index = receipts(root)
    seen = set()
    for proof in proofs:
        try:
            day = proof["date"]
            receipt = index[symbol, day]
            if not receipt or day in seen or day not in archived or day not in source:
                raise ValueError("Official supplement has no unique archive receipt")
            # A restored row is never an independent bilateral Yahoo witness.
            if any(w["date"] in {p["date"] for p in proofs} for w in receipt["officialBasis"]["witnesses"]):
                raise ValueError("Circular official supplement evidence")
            wanted, recomputed = prove(receipt, archived[day], source, proof["raw"], normalize)
            if source[day] != wanted or recomputed != proof:
                raise ValueError("Official supplement differs from its evidence")
            seen.add(day)
        except (KeyError, TypeError, ArithmeticError) as exc:
            raise ValueError("Invalid official supplement evidence") from exc
