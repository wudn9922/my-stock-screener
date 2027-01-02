"""Small original-filing receipts for units and reporting labels that companyfacts cannot convey.

A receipt only qualifies the named issuer, accession, currency, standard, full-year column AND
matching printed EPS; it never changes other dates or skips the income/share cross-check.
"""
from datetime import date

SEC = "https://www.sec.gov/Archives/edgar/data/"
# Current covers, and the date through which these specific historical share bases were reviewed.
COVERS = {
    ("JL", "1948436", "USD", "us-gaap"):
        ("2027-01-02", "1948436/000121390026082287/ea0297859-20f_jlonggroup.htm"),
    ("LRE", "1888980", "JPY", "us-gaap"):
        ("2027-01-02", "1888980/000110465926121484/lre-20260630x20f.htm"),
    ("NOAH", "1499543", "CNY", "us-gaap"):
        ("2027-01-02", "1499543/000110465926050892/noah-20251231x20f.htm"),
    ("BCE", "718940", "CAD", "ifrs-full"):
        ("2027-01-02", "718940/000119312526095004/d86374d40f.htm"),
    ("GLBS", "1499780", "USD", "ifrs-full"):
        ("2027-01-02", "1499780/000110465926028476/glbs-20251231.htm"),
    ("DNN", "1063259", "CAD", "ifrs-full"):
        ("2027-01-02", "1063259/000110465926036912/dnn-20251231x40f.htm"),
}
NOAH = {
    "0001193125-16-557500": ("d145483d20f.htm", {2013:(11.28,5.64), 2014:(15.82,7.91), 2015:(18.31,9.15)}),
    "0001193125-18-140948": ("d522095d20f.htm", {2015:(18.31,9.15), 2016:(22.08,11.04), 2017:(25.90,12.95)}),
}
# Denison's FY2020 audited statement p.2 labels the *weighted shares* as thousands.
# Its accounting policy (note 2.O) identifies the common shareholders' loss used in EPS.
DNN = {"2019-12-31": (-18141000,590343), "2020-12-31":(-16283000,628441)}


def receipt(symbol, cik, tax, ccy, acc, end, day, values):
    current = COVERS.get((symbol,cik,ccy,tax))
    if not current or not 0 <= (date.fromisoformat(day)-date.fromisoformat(current[0])).days <= 400:
        return {}
    result = {"coverUrl": SEC + current[1], "termsReviewedThrough":current[0], "basisFactor":1, "ordinaryDivisor":1}
    file = None
    if (symbol,acc,end) in {("JL","0001213900-26-082287","2026-03-31"),("LRE","0001104659-26-121484","2026-06-30")}:
        printed = (2765465,3667169,.75) if symbol == "JL" else (642260000,13641900,47.08)
        income, shares, eps = printed
        if values.get("income") != {income} or values.get("dilutedShares") != {shares} or values.get("epsDiluted") != {eps}:
            return {}
        file = current[1].rsplit("/",1)[1]
        result.update(originalCommonIncome=income,originalWeightedShares=shares)
    elif symbol == "NOAH" and acc in NOAH:
        file, columns = NOAH[acc]
        pair = columns.get(int(end[:4])) if end.endswith("-12-31") else None
        if not pair or values.get("epsDiluted") != {pair[0]}:
            return {}
        # Ten ordinary shares after the October 2023 subdivision represent one old share;
        # each ADS now represents five. The issuer prints the ADS amount itself (rounding matters).
        result.update(basisFactor=5,ordinaryDivisor=10,printedAds=pair[1],
                      actionUrl=SEC+"1499543/000110465924050790/noah-20231231x20f.htm")
    elif symbol == "BCE" and acc == "0001193125-20-069763":
        raw = {"2018-12-31":3.10, "2019-12-31":3.37}.get(end)
        if raw is None or values.get("joint") != {raw}:
            return {}
        file = "R1.htm"
    elif symbol == "GLBS" and acc == "0001104659-21-043172" and end == "2018-12-31" and values.get("joint") == {-111.6}:
        file = "tm219749d1_20f.htm"
        result["restatedThrough"] = "2020-10-21"
        result["actionUrl"] = SEC+"1499780/000110465920117144/tm2033986d1_6k.htm"
    elif symbol == "DNN" and acc == "0001654954-21-002391" and end in DNN:
        income, thousands = DNN[end]
        if values.get("total") != {income} or values.get("joint") != {-.03} or values.get("basicShares") != {thousands}:
            return {}
        file = "dnn_ex991.htm"
        result.update(originalCommonIncome=income, originalWeightedShares=1000*thousands)
    else:
        return {}
    result["columnUrl"] = SEC + f"{cik}/{acc.replace('-', '')}/{file}"
    return result
