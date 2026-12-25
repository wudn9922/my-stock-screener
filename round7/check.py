"""檢查一份草稿：python3 check.py 股票代號。列出要改的點，沒有就印 OK。"""
import json, re, sys
import calendar
import datetime as dt
from pathlib import Path

SCENARIO_KINDS = ("earnings-trend", "margin-now", "loss-year", "spread-year", "rate-lag", "margin-year", "pretax-year", "demand-drop", "one-off", "other-income", "interest-cost", "product-loss")


def now():
    return dt.datetime.now(dt.timezone.utc)


MARGIN_KINDS = {"margin-now", "margin-year", "pretax-year"}
RISK_WORDS = (
    ("loss-year", r"呆帳|壞帳|違約|信用損失|備抵|理賠|損失率|天災|巨災"),
    ("spread-year", r"利差|淨利息|存款成本|放款利率|降息"),
    ("one-off", r"一次性|退款|稅務利益"),
    ("rate-lag", r"費率|調價|公用事業委員會|監管機關核准"),
    ("interest-cost", r"利息|(?<!毛)(?<!淨)利率|借款|負債|舉債|再融資"),
    ("other-income", r"業外|匯兌|投資收益|股利收入|一次性利益|賣掉|出售|分拆"),
    ("margin", r"毛利|稅前利益率|稅前淨利率|利潤率|合約報價|人事費用|成本|原料|原物料|銅價|工資|降價|價格戰|殺價|匯率|關稅|產品組合"),
    ("demand-drop", r"需求|訂單|客戶|銷量|銷售|營收|出貨|競爭|市占|庫存|來客"),
)
COUNTER_FACT = re.compile(r"目前沒有看到相反的證據|反證|相反(?:地|的證據)|不過|(?<!不)但是?|然而")
COUNTERPOINT = re.compile(COUNTER_FACT.pattern + r"|若[^。]{0,40}(?:回升|改善|維持|成長|恢復|沒有|未)|不成立|沒有發生|抵銷|減輕|風險就")
# Dates in Traditional Chinese reports, including the stock's filing date without its year.
# Do not mistake a dollar figure, a percentage range, or a quarter number for a date.
COUNTER_DATE = re.compile(
    r"(?<!\d)(?:(?:(?P<cy>\d{4})\s*年\s*)?(?P<cm>\d{1,2})\s*月(?:\s*(?P<cd>\d{1,2})\s*[日號])?"
    r"|(?P<ny>\d{4})[-/](?P<nm>\d{1,2})(?:[-/](?P<nd>\d{1,2}))?(?![\d/-])"
    r"|(?<![\d/])(?P<sm>\d{1,2})/(?P<sd>\d{1,2})(?![\d/]))")
REVENUE_GROWTH = re.compile(
    r"(?:營收|營業收入|銷售額|收入)(?P<context>[^。；，,%％\d]{0,16}?)"
    r"(?:(?<!去)年(?:增(?:幅|率)?|成長(?:率)?|成長幅度)|同比(?:增長|成長|增加)|成長|"
    r"(?:較|比|相較於?)\s*去年(?:同(?:期|季|月))?\s*(?:增加|成長|增長|增|高|多))"
    r"\s*(?:長|加|幅度?|率)?\s*(?:仍|仍然)?\s*(?:為|達到?|約|近|逾|了|有|超過)?\s*\+?\s*(?P<pct>\d+(?:\.\d+)?)\s*[%％]")
INPUT_WORDS = re.compile(r"reported(?:Trend|Falls)|quantitative|monthlyRevenue|netIncome|YoY|TTM|segmentEvidence|\bnull\b")
FIGURE = re.compile(r"(?<![\d.,A-Za-z])(\d[\d,]*(?:\.\d+)?)\s*(%|％|個百分點|億|兆|百萬|萬|千萬|美元|元|倍)")


def digits_of(number):
    return number.replace(",", "").replace(".", "").strip("0")


def unsupported_figures(text, supplied):
    """Figures with a unit that no supplied number rounds to, at any scale (6,070 million is 60.7 億)."""
    known = {digits_of(value) for value in re.findall(r"\d[\d,]*(?:\.\d+)?", supplied)}
    found = []
    for match in FIGURE.finditer(text):
        want = digits_of(match[1])
        if len(want) < 2:
            continue
        near = any(value == want or len(value) > len(want) >= 2
                   and str(int(value[:len(want)]) + (value[len(want)] >= "5")).strip("0") == want for value in known)
        if not near:
            found.append(match[0])
    return list(dict.fromkeys(found))


def counter_dates(text, today):
    """Actual mentioned dates. An undated year means the most recent occurrence no later than today."""
    days = []
    for m in COUNTER_DATE.finditer(text):
        y, mo, d = (m["cy"] or m["ny"], int(m["cm"] or m["nm"] or m["sm"]),
                    m["cd"] or m["nd"] or m["sd"])
        for yr in ([int(y)] if y else range(today.year, today.year - 9, -1)):  # includes the last leap day
            try:
                # Month only: its latest possible day, not an invented early day within the period.
                day = dt.date(yr, mo, int(d) if d else calendar.monthrange(yr, mo)[1])
            except ValueError:
                continue
            if not d and (yr, mo) == (today.year, today.month):
                day = today
            if y or day <= today:
                days.append(day)
                break
    return days


def stale_counterfact(evidence, supplied, today):
    """Judge only the counterfact, not other (possibly newer) dated facts in the risk argument."""
    sentences = [s.strip() for s in re.split(r"[。！？!?\n]", evidence) if s.strip()]
    # A separate final 若… sentence says what would disprove the risk, not when the counter-evidence occurred.
    assumption = next((i for i in reversed(range(len(sentences))) if "假設" in sentences[i]), None)
    relevant = sentences[assumption:] if assumption is not None else sentences
    marked = next(((s, m) for s in reversed(relevant) if (m := COUNTER_FACT.search(s))), None)
    if marked:
        s, m = marked
        if m[0] == "目前沒有看到相反的證據":
            return False
        days = counter_dates(s[m.start():], today) or counter_dates(s, today)
    else:
        # Some reports put a dated fact directly after the explicit assumption, without writing 反證.
        tail = sentences[assumption + 1:] if assumption is not None else []
        fact = next((s for s in reversed(tail) if not re.match(r"^(?:若|如果|倘若|除非)", s)), "")
        days = counter_dates(fact, today)
    if not days:
        return False
    try:
        end = dt.date.fromisoformat(json.loads(supplied)["company"]["baseline"]["end"])
    except (TypeError, ValueError, KeyError):
        return False
    return all(day < end for day in days)


def revenue_growth_numbers(text, pct):
    # The percentage must describe revenue growth, not the simulated loss, margin or event frequency.
    for segment in re.finditer(r"[^。；;！？\n]+", text):
        clause = segment[0]
        for m in REVENUE_GROWTH.finditer(clause):
            before = clause[:m.start()].rsplit("，", 1)[-1]
            if (not re.search(r"假設|假如|如果|倘若|若|預期|預計|預測|去年|先前|上一季", before + m["context"])
                    and abs(float(m["pct"]) - pct) <= 0.5):
                yield segment.start() + m.start("pct"), segment.start() + m.end("pct")


def states_revenue_growth(text, pct):
    return next(revenue_growth_numbers(text, pct), None) is not None


def draft_faults(answer, sources, supplied, *, today=None):
    """What a careful editor would send back, as fixed sentences for one rewrite by the same model."""
    faults = []
    concern, evidence, ratio = answer["concern"], answer["evidence"], answer["affectedEarningsRatio"]
    sizes = {}
    for row in getattr(sources, "quantitative", ()):
        sizes.setdefault("margin" if row["kind"] in MARGIN_KINDS else row["kind"], row)
    cited = {row["kind"] for row in answer["quantitativeCitations"]}
    cited_ids = {row.get("id") for row in answer["quantitativeCitations"] if row["kind"] == "demand-drop"}
    narrative = concern + "。" + evidence
    rounded_growth = {}
    for row in getattr(sources, "quantitative", ()):
        if row["kind"] == "demand-drop" and row.get("id") in cited_ids and (pct := row.get("currentRevenueGrowthPct")) is not None:
            if not states_revenue_growth(narrative, pct):
                faults.append(f"state that current revenue is still growing {pct:.1f}% year over year, despite the assumed demand decline")
            for start, stop in revenue_growth_numbers(narrative, pct):
                rounded_growth[start, stop] = f"{pct:.1f}"
    matches = [kind for kind, words in RISK_WORDS if re.search(words, concern)]
    fitting = next((sizes[kind] for kind in matches if kind in sizes), None)
    mismatch = (("margin" in matches and "demand-drop" not in matches and cited == {"demand-drop"})
                or ("demand-drop" in matches and "margin" not in matches and cited and cited <= MARGIN_KINDS))
    if mismatch:
        fitting = sizes.get("margin" if cited == {"demand-drop"} else "demand-drop")
    if fitting and (ratio is None or cited == {"earnings-history"} or mismatch):
        faults.append(f"your risk has its own computed size: cite {fitting['id']} ({fitting['number']}) alone, use it as the ratio "
                      "and explain it with the figures in its excerpt")
    elif ratio is None and (row := next((sizes[kind] for kind in (*SCENARIO_KINDS, "earnings-history") if kind in sizes), None)):
        faults.append(f"the ratio did not hold: write 假設 and cite one size, like {row['number']}[{row['id']}], with the same number as the ratio")
    if len(sources) >= 3 and len(answer["news"]) + len(answer.get("officialAnnouncements", ())) < 2:
        faults.append("state dated facts from at least two different news items and list both ids in news")
    loss = {row["number"] for row in answer["quantitativeCitations"]}
    if len({match[0] for match in FIGURE.finditer(evidence)} - loss) < 2:
        faults.append("give at least two reported figures with their dates before the 假設")
    # Allow the same half-point tolerance through the generic figure check, but only for the verified
    # revenue-growth number at its own position. Unrelated percentages still need their own evidence.
    for (start, stop), replacement in sorted(rounded_growth.items(), reverse=True):
        narrative = narrative[:start] + replacement + narrative[stop:]
    if odd := unsupported_figures(narrative, supplied + (f" {ratio * 100:.1f}" if ratio is not None else "")):
        faults.append("these figures are not in the input, so correct or drop them: " + ", ".join(odd[:4]))
    if evidence.count("。") < 4:
        faults.append("write 5 to 7 complete sentences in the asked order")
    if not COUNTERPOINT.search(evidence):
        faults.append("add the strongest supplied fact against this risk and what would show that it is not happening")
    if stale_counterfact(evidence, supplied, today or now().date()):
        faults.append("the dated counterfact predates the baseline; use latest-quarter/monthly or later facts, "
                      "or write 目前沒有看到相反的證據 and state what would disprove the risk")
    if INPUT_WORDS.search(concern + evidence):
        faults.append("replace input field names and English abbreviations with plain Chinese")
    return faults


class Sources(list):
    pass


KEYS = {"concern", "evidence", "affectedEarningsRatio", "confidence", "news", "segmentEvidence", "riskEvidence", "quantitativeEvidence"}
here, symbol = Path(__file__).parent, sys.argv[1]
supplied = (here / "inputs" / f"{symbol}.txt").read_text(encoding="utf-8").split(" Input:\n", 1)[1]
data = json.loads(supplied)
answer = json.loads((here / "drafts" / f"{symbol}.json").read_text(encoding="utf-8"))
if not KEYS <= set(answer):
    sys.exit("missing keys: " + ", ".join(sorted(KEYS - set(answer))))
sources = Sources(data["news"])
sources.quantitative = data["quantitativeSources"]
rows = {row["id"]: row for row in sources.quantitative}
answer["quantitativeCitations"] = [rows[ref["id"]] for ref in answer["quantitativeEvidence"] if ref["id"] in rows]
print("\n".join("- " + fault for fault in draft_faults(answer, sources, supplied)) or "OK")
