# market-chart (Supabase Edge Function)

## 權證最佳買賣價

```http
GET /functions/v1/market-chart?warrantQuotes=066186.TW,04917T.TW,714060.TWO
X-Atlas-Token: <LINE ID token or atlasdev device token>
```

權證代號須帶 `.TW` 或 `.TWO`，可用逗號分隔。伺服器會正規化大小寫並去重。預設上限 20 檔，可用 `limit=40` 等值覆寫為 1 到 40 檔。超過上限回 HTTP 400，不截斷。登入、配額、CORS 與現有行情路由共用。

```json
{
  "asOf": 1795673460,
  "source": "twse-mis",
  "session": "closed",
  "results": {
    "04917T.TW": {
      "status": "available",
      "quoteTime": 1795671000,
      "bid": 2.07,
      "bidSize": 10,
      "ask": null,
      "askSize": null
    }
  }
}
```

`asOf` 是代理回應時間，`quoteTime` 是 MIS 掛單時間，單位都為 Unix 秒。`session` 依台北時間正規交易時段回 `regular` 或 `closed`。交易日仍由 MIS 資料日期確認。盤中超過 60 秒或跨日的掛單回 `stale` 並清空價量。收盤後可以回同日 13:30 快照，`session` 為 `closed`。

`results` 包含每一個請求代號。`available` 允許單邊有價，`no_book` 表示有效時間的空掛單，`no_quote` 表示代號、時間或欄位無可用報價，`stale` 保留過期的掛單時間，`source_unavailable` 表示 MIS 或佇列暫時不可用。各價格、數量及無法確認的時間以 `null` 表示。此路由回 HTTP 200 與逐檔狀態，驗證及配額錯誤則沿用既有 400、401、429、503 回應形狀。

Read-only Yahoo Finance history proxy with a best-effort Taiwan MIS overlay for today. The browser cannot call Yahoo directly
(no CORS), so Atlas (`atlas/src/market-data/EdgeYahooProvider.ts`) calls this function, which returns
Yahoo's **raw** chart JSON. Atlas normalizes and validates it client-side.

## MEXC 日 K 線（公開、僅讀取）

```http
GET /functions/v1/market-chart?mexcMarket=spot&mexcPair=BTC%2FUSDT
GET /functions/v1/market-chart?mexcMarket=futures&mexcPair=BTC_USDT
```

登入、來源限制及每次請求的既有行情配額不變。每次只查一個 USDT 交易對，僅接受上方兩個參數。
後端對固定的 `https://api.mexc.com` 送一個未簽名、無金鑰的 GET：現貨使用
[Spot Klines](https://www.mexc.com/api-docs/spot-v3/market-data-endpoints/klinecandlestick-data)，
合約使用 [Futures Candlestick Data](https://www.mexc.com/api-docs/futures/market-endpoints/get-candlestick-data)。
最多取 180 根日 K 線，只回傳開盤時間及開高低收量（現貨時間用毫秒，合約用秒）；不接觸 MEXC 私有帳戶、不下單、不替換為其他來源。

參數錯誤回 400 `mexc_invalid_request`，無交易對／日 K 線回 404 `mexc_pair_unavailable`，
上游錯誤（含限流）回 502 `mexc_unavailable`，不影響其他行情提供者的共用額度狀態。

## Sign-in and usage quota

Every request (except the `OPTIONS` preflight) needs header `X-Atlas-Token: <LINE ID token | atlasdev. device token>`.
The token is verified with LINE (or `atlas_device_session`) and cached per instance for 5 minutes by its SHA-256.
Each request then makes one call to `public.atlas_market_chart_quota` (`supabase/manual/atlas_market_chart_quota.sql`).
Limits live in `QUOTA_LIMITS` in `access.ts`: signed-in users 200 / 10 min and 3,000 / day, cloud users 600 / 15,000;
after 50,000 site requests per Asia/Taipei day only cloud users and the admin are served; the admin is never counted.

- 401 `{ ok:false, code:'LOGIN_REQUIRED', error }` — missing / malformed / rejected token.
- 429 `{ ok:false, code:'USER_WINDOW'|'USER_DAILY'|'SITE_DAILY', error, retryAfterSeconds }` + `Retry-After`.
- 503 `{ ok:false, code:'AUTH_UNAVAILABLE'|'QUOTA_UNAVAILABLE', error, retryAfterSeconds:60 }` — LINE / database unreachable
  (cloud users and the admin are still served when only the quota RPC fails).
- Secrets: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `LINE_LOGIN_CHANNEL_ID`, optional `ADMIN_LINE_USER_ID`
  (the same ones user-settings uses). All responses are `Cache-Control: private`, `Vary: X-Atlas-Token, Origin`.

`?analystEps=CRM` returns analysts' EPS and estimates of one US company to the owner only: the admin, and the account the
admin granted to themself in the Fugle self-grant. Everyone else gets 403. It is read from Yahoo at that moment and never
stored or published (the provider forbids redistribution); after a 429 it pauses for 15 minutes.

```
GET /functions/v1/market-chart?symbol=2330.TW&interval=1d&range=5y&events=1
```

| Parameter | Rule |
| --- | --- |
| `symbol` | US ticker (`NVDA`, `BRK-B`), Taiwan `\d{4,6}[A-Z]?.(TW|TWO)`, Yahoo index `^XXX`, or one of the four mainland indices (`000001.SS`, `000300.SS`, `399001.SZ`, `399006.SZ`). Mainland stocks are unsupported. Upper-cased; anything else → 400. |
| `interval` / `range` | Whitelisted pairs (see `validate.ts`): `5m`/`15m`/`30m` → `1d`,`5d`,`1mo`; `60m` → `5d`,`1mo`,`3mo`; `1d` → `1mo`…`10y`; `1wk`/`1mo` → `1y`…`max`. |
| `events` | `1` (default) adds `events=div,splits`; `0` omits them. |
| `prepost` | Optional `1`: Yahoo `includePrePost=true` and `Cache-Control: private, max-age=20`. Honored only for `interval=1m` and `1d`; ignored on every other interval. `interval=1m` is accepted only with `prepost=1`, a US ticker and `range=1d` (Atlas polls it once a minute for the open US chart's pre/post-market price, `atlas/src/market-data/liveExtendedQuotes.ts`). |

Batch live quotes (the site's once-a-minute refresh of the stocks on screen, `atlas/src/market-data/LiveQuotes.ts`):

```
GET /functions/v1/market-chart?quotes=AAPL,2330.TW,^GSPC
→ { "asOf": 1793722781, "results": { "AAPL": <chart JSON> , … }, "errors": { "XYZ": "not_found" } }
```

- Up to 40 symbols (same symbol rules as above; duplicates removed). Each is one Yahoo request
  `interval=1d&range=1mo` (no events), six at a time; the chart JSON keeps only `meta` (without
  `validRanges`/`tradingPeriods`), `timestamp` and `indicators.quote`.
- Each symbol is cached in the function instance for 20 s; the response has `Cache-Control: private, max-age=20`.
- After one `rate_limited` answer the rest of the batch is not requested (reported as `rate_limited`);
  the site then doubles its polling interval, up to five minutes.

Behaviour:

- Upstream: `https://query2.finance.yahoo.com/v8/finance/chart/<symbol>?interval=..&range=..&events=div%2Csplits&includePrePost=false`
  (`includePrePost=true` only for `prepost=1` on `1m`/`1d`)
  with a browser-like User-Agent and an 8 s timeout; on timeout/5xx/429 it retries `query1`.
- CORS: `Access-Control-Allow-Origin` is echoed only for `https://wudn9922.github.io` and
  `http://localhost:*` / `http://127.0.0.1:*`. Requests carrying any other `Origin` get 403. `OPTIONS` → 204
  (allows `X-Atlas-Token`, `Access-Control-Max-Age: 86400`). Requests without an `Origin` still need a token.
  Optional env `ALLOWED_ORIGINS` (comma list) replaces the default origin list (localhost stays allowed).
- Caching: `Cache-Control: private, max-age=60` for intraday intervals, `max-age=600` for `1d`/`1wk`/`1mo`,
  `max-age=20` for `prepost=1`.
- Errors are sanitized JSON `{"error":{"code","message"}}` with `Cache-Control: private, no-store`:
  400 `invalid_symbol|invalid_interval|invalid_range|invalid_events`, 403 `origin_not_allowed`,
  404 `not_found`, 405 `method_not_allowed`, 502 `upstream_error`, 503 `rate_limited`.

`validate.ts` holds all pure logic and is unit-tested from Atlas
(`atlas/tests/market-chart-function.test.ts`, run by `npm test`).

## Deploy

```sh
supabase login                      # or export SUPABASE_ACCESS_TOKEN=<personal access token>
supabase functions deploy market-chart --no-verify-jwt --project-ref bxhqpfeberqbtxymghyt
```

`--no-verify-jwt` is required: Atlas calls the function without a Supabase key. Automatic deployment:
`.github/workflows/supabase-functions.yml` runs on pushes to `main` that touch this folder (or manually)
once the repository secret `SUPABASE_ACCESS_TOKEN` exists; without it the workflow only prints a notice.

MEXC does not require any new Supabase or exchange secrets. For a deployment that includes the MEXC chart UI,
confirm `Supabase Edge Functions` deployed the updated `market-chart`. An authenticated GET to each MEXC route
above should return HTTP 200 (without a token, HTTP 401); use BTC only, not a private holdings list.

Smoke test after deploying:

```sh
curl -i 'https://bxhqpfeberqbtxymghyt.supabase.co/functions/v1/market-chart?symbol=AAPL&interval=1d&range=1mo&events=0'   # 401
curl -i -H "X-Atlas-Token: $TOKEN" 'https://bxhqpfeberqbtxymghyt.supabase.co/functions/v1/market-chart?symbol=AAPL&interval=1d&range=1mo&events=0'
```

Apply `supabase/manual/atlas_market_chart_quota.sql` in the SQL editor before deploying this function.

Local run: `supabase functions serve market-chart --no-verify-jwt` (needs Docker).

## Limitations

Yahoo's chart endpoint is unofficial and may rate-limit or block cloud egress IPs (Supabase runs on
shared cloud infrastructure). Atlas then shows `暫時無法取得 <symbol> 行情，請稍後再試` and keeps any
cached data; nothing else on the site depends on this function.


## 台股盤中 MIS（維護者部署後生效）

只在台灣週一至週五 09:00–13:30，對 `.TW`、`.TWO`、`^TWII`、`^TWOII` 的 `interval=1d` 與 `?quotes=` 查詢 MIS。
對照為 `tse_2330.tw`、`otc_6488.tw`、`tse_t00.tw`、`otc_o00.tw`。股票尾碼字母支援 ETF，查詢保留代號大寫，例如 `tse_00632R.tw`；查詢網址使用固定主機與經驗證的代號。
既有 Yahoo 歷史／美股／分 K／週月原始請求、#224 的 5 分 K 補洞不變。MIS 與原 Yahoo 工作並行，完成後才覆蓋今天，不儲存或改寫任何永久 K 線。

- 同一批的台股只送一個 MIS 請求；adapter 每段最多 40 檔，超過分段。既有 `?quotes=` 上限仍為 40 檔。
- 同一 isolate 的請求串行，開始時間至少相隔 1 秒；成功與失敗都快取 15 秒，重疊查詢會重用快取。
  等候佇列超過 2.5 秒便退回 Yahoo，避免多人開頁時因節流而阻塞。跨 isolate 不共用此快取，也沒有新增背景排程。
- MIS 連線／讀取逾時為 2 秒；HTTP 失敗、MIS rtcode 非 0000、JSON／欄位格式錯誤、代號／市場不符、非今日日期、非法／未來時間都不使用。
  休市日若沿用上次交易日資料，會被同日檢查排除；前端仍沿用既有交易日曆與 LiveQuoteFeed。
- `d+t` 以 Asia/Taipei 轉換 Unix 秒。今日 K 棒固定當日 01:00 UTC；同交易日的不同時間戳只留一列（含 #224 補入的首筆 5 分 K）。過去列不變。
- `z` 空白／`-` 不轉成 0。只沿用本 isolate **同交易日**最近有效成交價，並保留那次實際成交時間；跨日清空。
  沒有可沿用的成交價時，只更新既有今日列的開高低與量、保留 Yahoo close；沒有今日列就不建立，亦不使用昨收充當現價。
  若部分覆蓋會使原 Yahoo close 與高低價矛盾，保留原 Yahoo 列。
- 個股 `v` 張 ×1000 轉成股，前端仍用現有張數顯示；指數不推測 MIS 成交量單位，保留 Yahoo volume 或 null。
- Yahoo 無法提供資料時，有完整有效 MIS 成交價才回傳一根今日 K，標記 `atlasHistoryUnavailable=true`，不產生假歷史。
  例如櫃買指數：前端保留原 TPEx 歷史，透過同一批次 feed 接上今日；漲跌採 MIS `y`，不建立假的昨日 K。
- 有有效 MIS 成交價時，meta 為 `atlasLiveSource=twse-mis`，並更新 regularMarketPrice／regularMarketTime／chartPreviousClose。
  僅有開高低量時為 `atlasOhlcSource=twse-mis`，不標示為 MIS 即時成交價。
  前端保留歷史來源，另標「證交所即時（非官方 API）」；只有 Yahoo 時恢復原來源／延遲標示。
- Yahoo 快取不保存 MIS 覆蓋值，避免 MIS 失敗或收盤後把舊 MIS 值當成 Yahoo 回傳。
  盤中台股日 K 的 HTTP cache 為 15 秒，其餘原快取維持；`?quotes=` 仍為 20 秒，前端仍每分鐘批次更新，沒有新增輪詢。

### 驗證與交付

實作測試只用依使用者提供的 `msgArray` 形狀製作的假資料；不連線真實證交所、Yahoo 或正式 Supabase。

```sh
deno check supabase/functions/market-chart/index.ts
deno lint supabase/functions/market-chart
cd atlas
npm run lint
npm run typecheck
npx vitest run
npm run build
VITE_PUBLIC_BASE=/my-stock-screener/atlas/ npm run build:pages
npm run test:site -- live-quotes.spec.ts market-calendar.spec.ts pr-a-quote-status.spec.ts
npx playwright test --config e2e-site/playwright.compact.config.ts live-quotes.spec.ts pr-a-quote-status.spec.ts
```

測試在 Deno 2.5.6 驗證；沒有增加產品依賴。`tests/market-chart-handler.test.ts` 直接執行入口程式，所有上游都注入假 fetch；
`tests/twse-mis.test.ts` 涵蓋分批／節流／快取、跨日與空價、成交量、無量指數、失敗、非交易時段與來源還原。
瀏覽器涵蓋上市、上櫃、加權、櫃買，今日 K／來源及下一分鐘更新，並保留美股與既有盤中回歸。

發布由維護者依上方既有 Deploy 步驟執行：先發布包含來源標示的前端（相容舊函式），再部署 `market-chart`。
兩端向後相容；不需 SQL、資料遷移、新環境變數或 API key。此 PR 不部署、不觸發正式 workflow，也不合併。


### 本地驗證紀錄（2026-11-05）

- Deno 2.5.6 check、lint（3 個函式檔）、npm lint／typecheck，152 個 Vitest 檔／1,909 測試，普通與 Pages 建置全部通過。
- 合併最新 main #222 後，相關桌機／390px 回歸 111 個通過；修正原先寫死的圖內「延遲」標籤後，27 個報價案例再跑通過。
- 375px Chromium／WebKit 40 個案例全部通過；既有 IPO 搜尋增加就緒斷言後，五種配置（3＋2）再次全數通過。所有原有斷言與門檻保留；
  IPO 測試補上等待頁面標題渲染的就緒斷言，避免手機版尚未渲染時誤判為桌機搜尋。
- 共 10 張合成行情截圖，含桌機、390px Chromium／WebKit、375px Chromium／WebKit：
  [加權指數桌機](../../../atlas/docs/screenshots/twse-mis/index-desktop-chromium.png)、
  [加權指數 iPhone 375px](../../../atlas/docs/screenshots/twse-mis/index-iphone375-webkit.png)、
  [個股桌機](../../../atlas/docs/screenshots/twse-mis/stock-desktop-chromium.png)、
  [個股 iPhone 375px](../../../atlas/docs/screenshots/twse-mis/stock-iphone375-webkit.png)。

未以實機 iPhone 或真實 MIS 連線測試，不宣稱部署或獨立審查通過。完整 GitHub CI 結果另列於 PR。

### 台股收盤估量專用：同源整股五分量

`GET ?volumeProfile=fugle-5m-v1&symbol=2330.TW` 僅限既有富果管理員及已授權的本人副帳號；每次讀取含快取命中均重新驗證。對外 `private, no-store`；不讀日 K、Yahoo、MIS 或零股，不變更資料庫、金鑰或配額。一次冷讀最多取得標的資料、今天的原生 5 分 K、一份截至昨天的 45 日曆天歷史 5 分 K；每個上游請求先通過既有限流。單一實例只在記憶體保留有限筆投影，先前日期與今天分開快取。只有估量要求富果當日標的狀態的查詢結果未滿 120 秒，若重查失敗不沿用舊的正常狀態；原圖表的交易單位仍沿用同日快取。收盤後的權限確認可附上 accessOnly=1（僅接受三個參數）；相同驗證與授權通過才回傳 version、symbol、authorized，不讀金鑰、行情或配額。

資格為 TWD、一般股票及已驗證標準交易單位。依[富果歷史Ｋ線](https://developer.fugle.tw/docs/data/http-api/historical/candles/)及[日內Ｋ線](https://developer.fugle.tw/docs/data/http-api/intraday/candles/)的整股分Ｋ口徑，回傳單位為股。13:25–13:30 無連續撮合棒；只有正量的原生 13:30 撮合列才落入最終時槽。盤中前一根完成要有後續來源列作證，收到回應的時間本身不是成交時間。富果的分 K 由成交彙整，沒有成交的 5 分鐘不會有資料列，也從不回傳 0（2026-12-31 以 22 檔、32 個交易日核對：有缺格的日子，5 分加總與日總量的比例和無缺格的日子相同），因此兩列之間的缺格以 0 表示。缺格太長（一般股票超過 6 格、成交稀疏的股票超過 18 格）可能是停牌或來源中斷，仍視為未知；平時每格都有成交的股票缺收盤撮合列，也視為未知。今日只補到最後收到的一列為止。歷史失敗只保留通過驗證的今日量。
