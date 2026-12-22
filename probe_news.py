import datetime as dt, requests, sys
from scripts import build_conservative_pe as m
T = dt.date(2026, 12, 22)
for sym, mk, name in (("ZTS","US","Zoetis Inc."),("MMS","US","MAXIMUS, INC."),("UHS","US","UNIVERSAL HEALTH SERVICES INC"),("2330.TW","TW","台積電"),("2308.TW","TW","台達電"),("6201.TW","TW","亞弘電"),("POWL","US","POWELL INDUSTRIES INC"),("CME","US","CME GROUP INC."),("2834.TW","TW","臺企銀")):
    try: rows = m.news_items(requests.Session(), sym, mk, name, T, days=183)
    except Exception as e: print("##", sym, type(e).__name__, e); continue
    print("##", sym, len(rows), "snippets", sum("snippet" in r for r in rows), "google", sum("news.google.com" in r["url"] for r in rows))
    for r in rows[:10]: print("   ", r["date"], r["title"][:90], "|", r.get("publisher"), "|", r.get("snippet","")[:130])
