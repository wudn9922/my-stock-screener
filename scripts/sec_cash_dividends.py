"""Extract issuer statements from a complete EDGAR submission (no network)."""

from datetime import datetime
from decimal import Decimal
import re

from lxml import html, etree

from breakout_alert.us_cash import NY

FORMS = {"8-K", "8-K/A", "6-K", "6-K/A"}
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
DATE = rf"(?:{MONTH} \d{{1,2}},? \d{{4}}|\d{{1,2}} {MONTH} \d{{4}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|\d{{4}}-\d\d-\d\d)"
NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
AMOUNT = re.compile(
    rf"(?<![a-z])(?:(US|NT|C|CA)?\$ *({NUMBER})\)?|({NUMBER}) cents)"
    r"(?: (?:quarterly|cash|dividend|regular|special|monthly))* per "
    r"(?:outstanding )?(?:ordinary |common |Class [A-Z] (?:and Class [A-Z] )?)?(share|ADS)\b",
    re.I,
)
CASH_ANNOUNCEMENT = re.compile(
    rf"announced (?:a |its )?(?:quarterly |regular )?cash dividend of {AMOUNT.pattern}"
    rf"(?:,? (?:that|which))? will be paid (?:on )?{DATE},? to (?:stock|share)holders of record (?:as of |on )?{DATE}",
    re.I,
)
ANNOUNCED_CLASSES = re.compile(
    r",? on each of (?:the )?(?:company[’']s )?(?:Class [A-Z],? (?:and )?)+shares\b",
    re.I,
)
RECORD = re.compile(
    rf"(?:of record|record date|transfer records|record holders)\b[^;•]{{0,110}}?({DATE})", re.I
)
PAY = re.compile(
    rf"(?<!re)(?:payable|(?:will|to) be paid|payment (?:date|of)) (?:on |of |is )?({DATE})", re.I
)
EX = re.compile(rf"\bex[- ](?:dividend(?: date)?|date) (?:is |on |of |will be )?({DATE})", re.I)
ACTION = re.compile(
    r"\b(?:declar(?:es?|ed|ation)|approved|raised|will pay|will be increased|"
    r"announced(?= (?:a |its )?(?:quarterly |regular )?cash dividend of )|"
    r"correct(?:s|ed|ion)|amend(?:s|ed)|cancel(?:s|led|ed)|rescind(?:s|ed)|"
    r"postpon(?:es|ed)|delay(?:s|ed)|reschedul(?:es|ed))\b",
    re.I,
)
DIV = re.compile(r"\b(?:dividend|distribution)s?\b", re.I)
EXCLUDED = re.compile(
    r"\b(?:preferred|preference|bonds?|notes due|debentures?|depositary share|"
    r"stock split|dividend in shares|dividend of shares|in lieu of|dividend on (?:its |the )?debt|debts?|senior notes|interest payment)\b",
    re.I,
)
ACC = r"\d{10}-\d{2}-\d{6}"
TABLE = re.compile(
    r"(Declared Ex-Dividend Date )?Record Date Payment Date "
    r"(?:Amount Per Share|Amount \(\$ per share\)|Distribution per (?:Common )?Share(?: Common Stock)?) ",
    re.I,
)
# Only the immediately attached common-stock caption supplies a year.
MONTHLY = re.compile(
    rf"Common Stock: \$ *({NUMBER}) per share of common stock for each of "
    rf"({MONTH}(?:, {MONTH})*,? and {MONTH}) (\d{{4}}), payable per the table below[.:] "
    r"Record Date Payment Date Cash Distribution ",
    re.I,
)
SHORT_ROW = re.compile(rf"({MONTH}) (\d{{1,2}}) ({MONTH}) (\d{{1,2}}) \$ *({NUMBER})(?= |$)", re.I)
SHARED = re.compile(
    rf"(?P<leg>dividend of \$ *{NUMBER} per share on (?:the )?Common Stock) and on "
    r"(?:the )?(?:Series [A-Z] and )?Series [A-Z] ESOP Convertible Class [A-Z] Preferred Stock"
    rf"(?: of the Company)?, (?P<dates>payable on (?:or after )?{DATE} to Common Stock "
    rf"(?:share|stock)holders of record (?:at the close of business )?on {DATE})",
    re.I,
)
EACH_CLASS = re.compile(
    rf"cash dividend of (?:US)?\$ *({NUMBER}) payable on {DATE} to (?:stock|share)holders of record "
    rf"for each of (?:the Company[’']s )?(?:Class [A-Z],? (?:and )?)+shares as of {DATE}",
    re.I,
)


def iso(s):
    if s:
        for fmt in ("%B %d %Y", "%b %d %Y", "%m/%d/%Y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y"):
            try:
                return (
                    datetime.strptime(s.replace(",", "").replace(".", "").replace("Sept ", "Sep "), fmt)
                    .date()
                    .isoformat()
                )
            except ValueError:
                pass
    return None


def unique(pattern, text):
    matches = pattern.findall(text)
    return iso(matches[0]) if len(set(matches)) == 1 else None


def kind(text):
    if re.search(r"\bspecial\b", text, re.I):
        return "special"
    if re.search(r"\b(?:VROC|variable return of cash)\b", text, re.I):
        return "variable"
    if re.search(r"\b(?:supplemental|extraordinary|extra)\b", text, re.I):
        return "supplemental"
    return "regular"


def security(text, target):
    if re.search(r"\b(?:ADSs?|ADRs?)\b", text, re.I):
        return "ADS", target == "ADS"
    classes = sorted(set(re.findall(r"\bClass ([A-Z])\b", text, re.I)))
    if classes:
        # "Class A and B" is not unlettered common. Only named classes can match.
        return ",".join(classes).upper(), target in [c.upper() for c in classes]
    common = re.search(r"\bcommon (?:share|stock)", text, re.I)
    return ("common" if common else "unspecified"), target == "ordinary" or (
        target == "Common" and bool(common)
    )


def event(base, issuer, text, amount, currency, record, pay, direct=None, action="declare", label=None):
    share, matched = security(label or text, issuer["shareClass"])
    category = kind(label or text)
    refs = []
    if action != "declare":
        refs = re.findall(ACC, text) + [v for s in re.findall(DATE, text, re.I) if (v := iso(s))]
    return dict(
        base,
        special=category == "special",
        amount=format(Decimal(amount).normalize(), "f") if amount else None,
        currency=currency,
        record=record,
        pay=pay,
        directEx=direct,
        shareClass=share,
        matched=matched,
        kind=category,
        action=action,
        references=refs,
        excerpt=text.strip(),
    )


def tables(text, base, issuer, currency):
    for header in MONTHLY.finditer(text):
        months = re.findall(MONTH, header[2], re.I)
        pos = header.end()
        batch = []
        for month in months:
            m = SHORT_ROW.match(text, pos)
            if (
                not m
                or month.lower() != m[1].lower()
                or month.lower() != m[3].lower()
                or Decimal(m[5]) != Decimal(header[1])
            ):
                break
            record, pay = iso(f"{m[1]} {m[2]} {header[3]}"), iso(f"{m[3]} {m[4]} {header[3]}")
            if not record or not pay or record > pay:
                break
            batch.append(
                event(
                    base,
                    issuer,
                    header[0] + m[0],
                    m[5],
                    currency,
                    record,
                    pay,
                    action="revise" if base["form"].endswith("/A") else "declare",
                )
            )
            pos = m.end() + 1
        else:
            if not SHORT_ROW.match(text, pos):
                yield from batch
    for header in TABLE.finditer(text):
        context = text[max(0, header.start() - 95) : header.end()]
        if "dividend" not in context.lower() and "distribution" not in context.lower():
            continue
        if not header[1] and "common" not in context.lower():
            continue
        # The class belongs to the table's own header, not the mixed-class
        # introductory sentence. A preferred table cannot match either heading.
        explicit_common = re.search(r"\b(?:Common Share|Common Stock) $", header[0], re.I)
        if EXCLUDED.search(context) and not header[0].lower().endswith(" common stock "):
            if not explicit_common or not re.search(
                r"\bdeclared the following distributions to common and preferred stockholders: ", context, re.I
            ):
                continue
            context = re.search(r"\bdeclared the following distributions .+", context, re.I)[0]
        left = rf"{DATE} ({DATE}) " if header[1] else rf"(?:{MONTH} \d{{4}} )?"
        row = re.compile(rf"{left}({DATE}) ({DATE}) \$? *({NUMBER})(?= |$)", re.I)
        pos = header.end()
        while match := row.match(text, pos):
            record, pay, value = match.groups()[-3:]
            yield event(
                base,
                issuer,
                context + ("… " if pos != header.end() else "") + match[0],
                value,
                currency,
                iso(record),
                iso(pay),
                iso(match[1]) if header[1] else None,
                action="revise" if base["form"].endswith("/A") else "declare",
            )
            pos = match.end() + 1


def prose(text, base, issuer, currency):
    starts = list(ACTION.finditer(text))
    for i, start in enumerate(starts):
        verb = start[0].lower()
        action = (
            "cancel"
            if verb.startswith(("cancel", "rescind"))
            else "revise"
            if verb.startswith(("correct", "amend", "delay", "postpon", "reschedul"))
            or base["form"].endswith("/A")
            else "declare"
        )
        end = min(start.start() + 780, starts[i + 1].start() if i + 1 < len(starts) else len(text))
        span = text[start.start() : end]
        if action != "declare" or verb == "will be increased":
            prefix = re.split(r"(?<=\.) (?=[A-Z])|•", text[max(0, start.start() - 110) : start.start()])[-1]
            span = prefix + span.split("•")[0]
        if action != "declare":
            if not verb.startswith("declar"):
                span = re.split(r"(?<=\.) (?=[A-Z])(?!The ex-)", span, maxsplit=1)[0]
            if not re.search(r"(?:dividends?|cash distributions?)\b", span, re.I) or not (
                verb.startswith(("cancel", "rescind", "postpon", "delay", "reschedul", "correct"))
                or RECORD.search(span)
                or PAY.search(span)
                or re.search(ACC, span)
            ):
                continue
        if re.search(
            r"\b(?:not|never|may|might|could|plans? to|expects? to|intends? to|if)\s+(?:have |be )?$",
            text[max(0, start.start() - 25) : start.start()],
            re.I,
        ):
            continue
        if (
            not DIV.search(span[:160])
            or TABLE.search(span)
            or re.search(r"\b(?:may(?! \d)|could|would|expects? to|subject to approval)\b", span[:65], re.I)
        ):
            continue
        if re.search(
            r"\b(?:cash or stock|in cash or|shareholders may elect|subsidiary|subsidiaries)\b",
            span[:160],
            re.I,
        ):
            continue
        # A mixed declaration can state preferred and common dates in separate
        # clauses. Do not take the first record date or the first dollar figure.
        pair = re.search(
            r" and (a [^.]{0,40}cash dividend of .{1,150}?) The [^.]{0,60}preferred stock dividend"
            r" .{1,240}? (common stock dividend is payable .{1,180})",
            span,
            re.I,
        )
        original = span
        shared = SHARED.search(span)
        if (
            shared
            and action == "declare"
            and not EXCLUDED.search(span[: shared.start()])
            and not AMOUNT.search(span[: shared.start()])
        ):
            # Keep the original mixed sentence as evidence, but bind only
            # the common leg and its own record clause.
            span = shared["leg"] + " " + shared["dates"].replace("on or after ", "on ")
        elif pair:
            span = pair[1] + " " + pair[2]
        elif EXCLUDED.search(span.split(" of record")[0].split("•")[0]):
            continue
        if re.search("pursuant to the table|as set forth in the table", span[:205], re.I):
            continue
        if re.search(r"\b(?:was|were|has been) paid\b", span[:200], re.I):
            continue
        if verb == "announced":
            # Only a committed cash amount with both dates. The narrow verb
            # alternative must not turn guidance or prior payments into a declaration.
            declaration = CASH_ANNOUNCEMENT.match(span)
            if not declaration:
                continue
            limit = declaration.end()
            if own_class := ANNOUNCED_CLASSES.match(span, limit):
                limit = own_class.end()
            # A following qualifier can change the security or make the cash
            # conditional. Recognize the complete sentence, not just its prefix.
            tail = span[limit:].lstrip()
            if tail and not re.match(r"^[.!?](?:\s|$)|^•", tail):
                continue
            span = span[:limit]
            payable = PAY.search(span)
            if not payable or not (paid_on := iso(payable[1])) or paid_on < base["accepted"][:10]:
                continue
        # Bind each leg to its own dates. Base + supplemental can share a
        # single payable clause or have separate pairs of record/payment dates.
        # Explicitly shared record/pay dates for distinct legs, never treat an
        # amount labeled VROC as an ordinary dividend. "Both payable" binds them.
        variable = r"(?:VROC|variable return of cash(?: \(VROC\))?)"
        shared_vroc = re.search(
            rf"\b(?:ordinary|regular) dividend of {AMOUNT.pattern} and (?:an? )?{variable} of "
            rf"{AMOUNT.pattern},? both payable ",
            span,
            re.I,
        )
        separator = r",? and (?=a [^,.]{0,40}supplemental (?:cash )?dividend)"
        if shared_vroc:
            separator += rf"| and (?=(?:an? )?{variable} of )"
        legs = re.split(separator, span, flags=re.I)
        for leg in legs:
            dates = leg if RECORD.search(leg) or PAY.search(leg) else legs[-1]
            rec, pay = (
                RECORD.search(dates),
                PAY.search(dates) or re.search(rf"payment of the ({DATE}) dividend", dates, re.I),
            )
            if not pay and re.search(r"\bwill pay\b", leg, re.I):
                pay = re.search(rf"per share on ({DATE})", leg, re.I)
            if action == "declare" and not (
                rec
                or pay
                or re.search(r"\bpayable\b", dates, re.I)
                or (
                    AMOUNT.search(leg[:120])
                    and re.search(r"\bcash dividend\b", leg[:100], re.I)
                    and not re.search(r"and paid|totaling", leg[:150], re.I)
                )
            ):
                continue
            limit = max([m.end() for m in (rec, pay) if m] or [min(245, len(dates))])
            if ex := EX.search(dates[: limit + 100]):
                limit = max(limit, ex.end())
            if verb == "announced":
                # The immediate class list may follow both dates.
                limit = len(span)
            fragment = dates[:limit] if dates == leg else leg + " and " + dates[:limit]
            if re.search(r"of record as of [A-Za-z]+ \d+, [A-Za-z]+ \d+,", fragment, re.I):
                continue
            if EXCLUDED.search(fragment) or re.search(
                r"\b(?:subject to (?:the )?(?:approval|closing)|contingent|in stock|in kind|instead of cash|up to)\b",
                fragment,
                re.I,
            ):
                continue
            amount_text = re.split(
                r"\b(?:annualized|prior semiannual|prior quarterly)\b", leg[:limit], flags=re.I
            )[0]
            amount_text = re.split(r", (?:up|down) from (?=(?:\$|[0-9]))", amount_text, flags=re.I)[0]
            amounts = list(AMOUNT.finditer(amount_text))
            if (
                len(amounts) == 2
                and re.search(r"\bfrom \$", leg, re.I)
                and " to " in leg[amounts[0].end() : amounts[1].start()]
            ):
                amounts = amounts[1:]
            amount, unit = None, currency
            if len(amounts) == 1:
                m = amounts[0]
                amount = m[2] or Decimal(m[3]) / 100
                unit = {"NT": "TWD", "C": "CAD", "CA": "CAD", "US": "USD"}.get((m[1] or "").upper(), currency)
            elif not amounts and (each := EACH_CLASS.search(fragment)):
                amount = each[1]
            elif m := re.search(
                rf"(?:dividend|distribution) per (?:common )?share of \$({NUMBER})", leg, re.I
            ):
                amount = m[1]
            if not amounts and not amount and action == "declare" and not rec:
                continue
            if action == "declare" and (
                len(set(RECORD.findall(dates[: limit + 60]))) > 1
                or len(set(PAY.findall(dates[: limit + 60]))) > 1
            ):
                rec = pay = None
            if action != "declare" and not verb.startswith("declar"):
                fragment = leg
            if shared and leg.startswith(shared["leg"]):
                fragment = original[: shared.end()]
            elif pair:
                fragment = original[: original.index(pair[2]) + limit - len(pair[1]) - 1]
            yield event(
                base,
                issuer,
                fragment,
                amount,
                unit,
                iso(rec[1]) if rec else None,
                iso(pay[1]) if pay else None,
                iso(ex[1]) if ex else None,
                action,
                label=leg[:limit],
            )


_SPLIT_CASH = re.compile(
    rf"trading is expected to commence on a split-adjusted basis at market open on "
    rf"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday), )?(?P<effective>{DATE})\. "
    rf"[\w .,&'’]{{1,100}} is increasing its quarterly cash dividend by {NUMBER}% "
    rf"from \$ *{NUMBER} per share to \$ *(?P<pre>{NUMBER}) per share of common stock\. "
    rf"The increased dividend is equivalent to \$ *(?P<amount>{NUMBER}) per share "
    rf"on a post-split basis and will be paid on "
    rf"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday), )?(?P<pay>{DATE}),? to all shareholders of record on "
    rf"(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday), )?(?P<record>{DATE})",
    re.I,
)


def split_cash(text, base, issuer, currency):
    if currency != "USD" or base["form"].endswith("/A"):
        return
    for m in _SPLIT_CASH.finditer(text):
        effective, record, pay = (iso(m[k]) for k in ("effective", "record", "pay"))
        if effective and record and pay and base["accepted"][:10] < effective < record <= pay:
            yield dict(
                event(base, issuer, m[0], m["amount"], currency, record, pay, label="common stock"),
                splitEffective=effective,
                preSplitAmount=m["pre"],
            )


def foreign_ads(text, base, issuer):
    # A US depositary share is not one home-market share. Never infer an
    # exchange rate, a ratio or the US ex-date from a local-market date.
    for pair in re.finditer(
        rf"ex-dividend date and the record date [^.;]{{0,150}}?\(ADSs\) will be ({DATE})", text, re.I
    ):
        yield event(base, issuer, pair[0], None, None, iso(pair[1]), None, iso(pair[1]))
    for match in re.finditer(
        rf"US\$({NUMBER}) per ADS\. (?:It|The dividend) will be paid on ({DATE})"
        rf" to holders of record on ({DATE})",
        text,
        re.I,
    ):
        yield event(base, issuer, match[0], match[1], "USD", iso(match[3]), iso(match[2]))
    ads = re.findall(rf"ADSs \(US\$\) ({NUMBER})", text, re.I)
    ex = unique(re.compile(rf"Ex- *Dividend Date for ADSs ({DATE})", re.I), text)
    rec = unique(re.compile(rf"Record Date ({DATE})", re.I), text)
    pay = unique(re.compile(rf"Payment Date ({DATE})", re.I), text)
    if len(ads) == 1 and ex and rec and pay:
        sections = re.findall(
            rf"ADSs \(US\$\) {NUMBER}|Ex- *Dividend Date for ADSs {DATE}|Record Date {DATE}|Payment Date {DATE}",
            text,
            re.I,
        )
        yield event(base, issuer, " … ".join(sections), ads[0], "USD", rec, pay, ex)


def extract(body, issuer, accession, observed=None):
    """Verify the index identity before examining the main document and EX-99s."""
    head, *parts = body.split(b"<DOCUMENT>")
    h = head.decode("ascii", "replace")
    form = re.search(r"CONFORMED SUBMISSION TYPE:\s*(\S+)", h)
    stamp = re.search(r"<ACCEPTANCE-DATETIME>(\d{14})", h)
    if (
        not form
        or form[1] not in FORMS
        or not stamp
        or b"</SEC-DOCUMENT>" not in body
        or not re.fullmatch(ACC, accession)
        or not re.search(r"ACCESSION NUMBER:\s*" + accession + r"\b", h)
        or issuer["cik"] not in re.findall(r"CENTRAL INDEX KEY:\s*(\d+)", h)
    ):
        raise ValueError("unexpected or incomplete EDGAR submission")
    if len(re.findall(r"CENTRAL INDEX KEY:", h)) != 1:
        # Joint filings may describe a different registrant's distributions.
        return []
    accepted = datetime.strptime(stamp[1], "%Y%m%d%H%M%S").replace(tzinfo=NY)
    base = dict(
        symbol=issuer["symbol"],
        cik=issuer["cik"],
        accession=accession,
        form=form[1],
        accepted=accepted.isoformat(),
        knownAt=max(accepted, observed or accepted).isoformat(),
    )
    results = {}
    for part in parts:
        typ = re.search(rb"<TYPE>([^\r\n]+)", part)
        name = re.search(rb"<FILENAME>([\w.-]+)", part)
        if not typ or not name or not re.fullmatch(rb"(?:[68]-K(?:/A)?|EX-99(?:[.-]\d+)?)", typ[1].strip()):
            continue
        raw = part.partition(b"<TEXT>")[2].partition(b"</TEXT>")[0]
        if not raw.strip() or b"<PDF>" in raw:
            continue
        try:
            root = html.fromstring(raw.decode("utf8", "replace"))
        except etree.ParserError:
            continue
        for node in root.xpath('//head|//script|//style|//*[name()="ix:hidden"]'):
            node.drop_tree()
        text = " ".join(" ".join(root.itertext()).replace("\u200b", "").split())
        text = re.sub(r"\S+@\S+", "[redacted]", text)
        doc = dict(base, file=name[1].decode())
        currency = (
            "CAD"
            if re.search("in Canadian dollars unless", text, re.I)
            else "USD"
            if issuer["foreign"] == "0"
            else None
        )
        if not DIV.search(text):
            continue
        rows = (
            foreign_ads(text, doc, issuer)
            if issuer["shareClass"] == "ADS"
            else (
                *tables(text, doc, issuer, currency),
                *prose(text, doc, issuer, currency),
                *split_cash(text, doc, issuer, currency),
            )
        )
        for row in rows:
            key = tuple(
                row[k]
                for k in ("record", "pay", "amount", "currency", "kind", "matched", "action", "directEx")
            )
            if key not in results or row.get("splitEffective"):
                results[key] = row
    # An undated summary repeated next to a full declaration is not another leg.
    complete = {(r["amount"], r["kind"]) for r in results.values() if r.get("record") or r.get("pay")}
    for k, r in list(results.items()):
        if r["action"] == "declare" and not (r["record"] or r["pay"] or r["directEx"]) and (
            not r["amount"] or (r["amount"], r["kind"]) in complete
        ):
            del results[k]
    # A complete, separately stated amount can replace a genuinely empty
    # duplicate, not a conflicting amount or different set of dates.
    complete_terms = {}
    for r in results.values():
        if r["action"] == "declare" and r["record"] and r["pay"] and r["matched"]:
            identity = (r["record"], r["kind"])
            if r["amount"]:
                complete_terms.setdefault(identity, []).append(r)
    for k, r in list(results.items()):
        alternatives = complete_terms.get((r["record"], r["kind"]), ())
        comparable = (r["pay"], r["currency"], r["directEx"])
        if r["action"] != "declare" or not r["matched"] or not r["pay"] or not alternatives:
            continue
        if not r["amount"] and any(
            comparable == (other["pay"], other["currency"], other["directEx"]) for other in alternatives
        ):
            del results[k]
        elif any(
            (r["amount"], *comparable) != (other["amount"], other["pay"], other["currency"], other["directEx"])
            for other in alternatives
        ):
            r["problem"] = "conflicting-terms"
    return list(results.values())
