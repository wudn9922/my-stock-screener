import re, sys, time, requests, datetime as dt, email.utils, xml.etree.ElementTree as ET
s = requests.Session(); T = dt.date(2026, 12, 22)
def get(q, tw, extra=""):
    p = dict(q=q, format="rss", mkt="zh-TW" if tw else "en-US", setlang="zh-hant" if tw else "en-us", count="30")
    if extra: p["qft"] = extra
    r = s.get("https://www.bing.com/news/search", params=p, timeout=20, allow_redirects=False)
    time.sleep(1)
    if r.status_code != 200: return r.status_code, []
    out = []
    for it in ET.fromstring(r.content).findall(".//item"):
        f = {c.tag.split("}")[-1].lower(): (c.text or "").strip() for c in it}
        d = email.utils.parsedate_to_datetime(f["pubdate"]).date()
        out.append(((T - d).days, f["title"], f.get("source"), re.sub("<[^>]+>", " ", f.get("description", ""))))
    return 200, out
for alias, tw in (("Zoetis", 0), ("MAXIMUS", 0), ("Universal Health Services", 0), ("lululemon athletica", 0), ("Lululemon", 0), ("Powell Industries", 0), ("台達電", 1), ("亞弘電", 1), ("臺企銀", 1)):
    forms = ([f'"{alias}" (lawsuit OR settlement OR investigation OR recall OR tariff)', f"{alias} lawsuit investigation", f'"{alias}" (competition OR rival OR "market share" OR downgrade OR "cuts guidance")', f"{alias} competition risk", f"{alias} earnings guidance", f'"{alias}"'] if not tw else
             [f'"{alias}" (訴訟 OR 調查 OR 罰款 OR 關稅)', f"{alias} 訴訟 調查", f"{alias} 競爭 市占", f"{alias} 毛利率 衰退", f"{alias} 財報 營收", f'"{alias}"'])
    for q in forms:
        for extra in ("", 'sortbydate="1"', 'interval="9"'):
            code, rows = get(q, tw, extra)
            half = [r for r in rows if r[0] <= 183]
            print("##", q, "|", extra, code, len(rows), "half", len(half), "month", sum(r[0] <= 30 for r in rows), "alias", sum(alias.lower() in r[1].lower() for r in half))
            if not extra:
                for r in half[:4]: print("    ", r[0], r[1][:110], "|", r[2], "|", r[3][:160])
code, rows = get("Zoetis", 0); print("raw", rows[:1])
