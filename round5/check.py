"""檢查一份草稿：python3 check.py 股票代號。列出要改的點，沒有就印 OK。"""
import json, re, sys
from pathlib import Path

SCENARIO_KINDS = ("earnings-trend", "margin-now", "loss-year", "spread-year", "rate-lag", "margin-year", "pretax-year", "demand-drop", "one-off", "other-income", "interest-cost", "product-loss")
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
COUNTERPOINT = re.compile(r"不過|但是?|然而|若[^。]{0,40}(?:回升|改善|維持|成長|恢復|沒有|未)|不成立|沒有發生|抵銷|減輕|風險就")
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


def draft_faults(answer, sources, supplied):
    """What a careful editor would send back, as fixed sentences for one rewrite by the same model."""
    faults = []
    concern, evidence, ratio = answer["concern"], answer["evidence"], answer["affectedEarningsRatio"]
    sizes = {}
    for row in getattr(sources, "quantitative", ()):
        sizes.setdefault("margin" if row["kind"] in MARGIN_KINDS else row["kind"], row)
    cited = {row["kind"] for row in answer["quantitativeCitations"]}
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
    if odd := unsupported_figures(concern + evidence, supplied + (f" {ratio * 100:.1f}" if ratio is not None else "")):
        faults.append("these figures are not in the input, so correct or drop them: " + ", ".join(odd[:4]))
    if evidence.count("。") < 4:
        faults.append("write 5 to 7 complete sentences in the asked order")
    if not COUNTERPOINT.search(evidence):
        faults.append("add the strongest supplied fact against this risk and what would show that it is not happening")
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
