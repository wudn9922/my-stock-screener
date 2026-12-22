import re, time, requests, xml.etree.ElementTree as ET
s = requests.Session()
def show(tag, url, params, ua=None):
    try:
        r = s.get(url, params=params, timeout=20, allow_redirects=False, headers={"User-Agent": ua} if ua else {})
        print("##", tag, r.status_code, len(r.content), r.headers.get("content-type"), r.headers.get("retry-after"), r.headers.get("location"))
        if r.status_code == 200:
            items = ET.fromstring(r.content).findall(".//item")
            print("  items", len(items))
            for it in items[:4]:
                f = {c.tag.split("}")[-1]: (c.text or "").strip() for c in it}
                print("   -", f.get("pubDate"), "|", f.get("title"), "|", f.get("source") or f.get("Source"), "|", f.get("link", "")[:200], "|", re.sub("<[^>]+>", " ", f.get("description", ""))[:260])
    except Exception as e:
        print("##", tag, type(e).__name__, str(e)[:200])
    time.sleep(2)
G = "https://news.google.com/rss/search"; B = "https://www.bing.com/news/search"
tw = dict(hl="zh-TW", gl="TW", ceid="TW:zh-Hant"); us = dict(hl="en-US", gl="US", ceid="US:en")
show("google tw", G, dict(q='"台積電" (股票 OR 財報 OR 2330) when:183d', **tw))
show("google us", G, dict(q='"Zoetis" (stock OR earnings OR ZTS) when:183d', **us))
show("google us legal", G, dict(q='"Lululemon" (lawsuit OR tariff OR investigation) when:30d', **us))
for ua in (None, "Mozilla/5.0"):
    show(f"bing tw {ua}", B, dict(q='台積電 競爭 三星', format="rss", mkt="zh-TW", setlang="zh-hant"), ua)
    show(f"bing us {ua}", B, dict(q='Zoetis earnings', format="rss", mkt="en-US", setlang="en-us"), ua)
show("bing small tw", B, dict(q='旭隼 財報', format="rss", mkt="zh-TW", setlang="zh-hant"), None)
show("bing us legal", B, dict(q='Universal Health Services lawsuit verdict', format="rss", mkt="en-US"), None)
show("yahoo us", "https://feeds.finance.yahoo.com/rss/2.0/headline", dict(s="ZTS", region="US", lang="en-US"), None)
show("yahoo tw", "https://tw.stock.yahoo.com/rss", dict(s="2330.TW"), None)
