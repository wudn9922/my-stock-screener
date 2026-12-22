# my-stock-screener

每日股票掃描與報告：產生 `docs/index.html`（GitHub Pages）、推播 LINE，並同步更新 `data/` 的 K 線 CSV。

## 讓每日報告準時（台灣時間 17:00）

GitHub Actions 的 `schedule` 不保證準時，實測常延遲 5～8 小時。
`schedule.yml` 內的 cron 只是備援；要準時，請用外部排程在 **台灣時間 17:00（UTC 09:00），週日～週五** 呼叫 `workflow_dispatch`。

GitHub 備援與外部觸發共用 16:47 開始的交付時段，跨午夜也不會另算一次。只有 Actions 確認該時段（或更晚的交付）已成功發布才略過；排隊、失敗或沒發布的執行不算。
手動在 Actions 頁面重跑時，維持 `delivery=false`（預設），不去重，也不會讓排程略過。

所有 GitHub Actions workflow 的分類與用途見 [docs/WORKFLOWS.md](docs/WORKFLOWS.md)。

### 1. 建立 GitHub token

GitHub → Settings → Developer settings → Fine-grained personal access tokens：

- Repository access：只選 `my-stock-screener`
- Repository permissions：**Actions → Read and write**（其他都不要）
- 到期日建議設 1 年，並記得到期前更換

### 2. 設定外部排程（二選一）

**Cloud Scheduler（已使用 GCP 時）**

```bash
gcloud scheduler jobs create http daily-stock-screener \
  --location=asia-east1 \
  --schedule="0 17 * * 0-5" \
  --time-zone="Asia/Taipei" \
  --uri="https://api.github.com/repos/wudn9922/my-stock-screener/actions/workflows/schedule.yml/dispatches" \
  --http-method=POST \
  --headers="Authorization=Bearer <GITHUB_TOKEN>,Accept=application/vnd.github+json,X-GitHub-Api-Version=2022-11-28,Content-Type=application/json" \
  --message-body='{"ref":"main","inputs":{"delivery":"true"}}'
```

**cron-job.org（免費、不用 GCP）**

- URL：`https://api.github.com/repos/wudn9922/my-stock-screener/actions/workflows/schedule.yml/dispatches`
- 方法：POST，時區 Asia/Taipei，週日～週五 17:00
- Headers：`Authorization: Bearer <GITHUB_TOKEN>`、`Accept: application/vnd.github+json`、`Content-Type: application/json`
- Body：`{"ref":"main","inputs":{"delivery":"true"}}`
- 成功時 GitHub 回傳 HTTP 204

週六美股報告範例：在 [cron-job.org](https://cron-job.org) 另建每週六 17:00（Asia/Taipei）的 POST，沿用上述 Headers，URL 改為 `https://api.github.com/repos/wudn9922/my-stock-screener/actions/workflows/schedule-us-saturday.yml/dispatches`，Body 為 `{"ref":"main","inputs":{"delivery":"true"}}`。請核對正式交付收據，手動預覽不算交付。

### 3. 驗證

排程跑過後，到 Actions 頁面確認 `Daily Stock Screener` 的觸發事件是 `workflow_dispatch`，且開始時間約為 17:00。正式交付須見到 `Scheduled delivery receipt <slot>`；已有成功交付時則只有 guard 說明，不會再發布。

更換 `LINE_ACCESS_TOKEN` 或收件人後，舊的 LINE 送達紀錄無法再驗證，每日 LINE 報告會先停止。請由 repository 擁有者手動執行一次 `Daily Stock Screener`，只填 `line_receipt_seed`（最後實際收到的 LINE 報告行情日，格式 `TW=YYYY-MM-DD,US=YYYY-MM-DD`）；這次不會發送，之後的排程就會恢復。

### 4. 讓其他排程加入外部觸發

下列每個 workflow 都用自己的 `/actions/workflows/<檔名>/dispatches`，Body 一律是 `{"ref":"main","inputs":{"delivery":"true"}}`（HTTP 請求中的布林輸入請寫成字串 `"true"`）。

| workflow | 選擇同一交付時段 |
|---|---|
| `schedule.yml` | 維持週日～週五台灣 17:00 觸發，共用同日 16:47 開始的時段 |
| `schedule-us-saturday.yml` | 每週六台灣 17:00（UTC 09:00），Body `{"ref":"main","inputs":{"delivery":"true"}}`，與 16:47（UTC 08:47）GitHub 備援共用同一時段 |
| `fundamentals.yml` | 台灣 01:23／04:23 外部觸發各自獨立；同夜 04:23 已有成功交付收據時，延遲的 03:37 GitHub 備援會略過 |
| `ma-recommendations.yml` | 每月 2 日與 3 日的備援共用一次月批次 |
| `breadth-calibration.yml`、`daily-watchdog.yml`、`dependency-audit.yml`、`generated-squash.yml` | 對應各自 GitHub cron |
| `margin-temperature.yml`、`tw-chips.yml`、`universe-full.yml`、`warrant-data.yml` | 對應各自 GitHub cron |
| `refresh-us-rates.yml` | 週一至週五 09:18 台北，與原 09:13 的 GitHub 時段共用收據 |
| `market-calendar.yml` | 每天 08:25 台北，與原 08:20 的 GitHub 時段共用收據 |
| `insider-buys-us.yml` | 週二至週六 16:13 台北，與原 GitHub 時段共用收據；若已設定，不再新增同一筆 |
| `conservative-pe-ai.yml`、`data-status.yml`、`market-extras.yml` | 每個 GitHub cron 時點各有交付 |
| `research-data.yml` | 原台股、美股配方照常；週二至週六 17:23 台北的 SEC 8-K 雷達、週日及週一 13:23 台北的 BTC 更新只由 GitHub cron 觸發，不配置外部觸發 |

上述利率、行事曆與內部人買進，資料狀態只依實際外部觸發與正式交付收據回報；尚未觀察到外部觸發不算逾期。HTTP 204 只表示 GitHub 接到請求，不代表資料已發布。

除上表例外外，建議安排於 [該 workflow 的 GitHub cron](docs/WORKFLOWS.md) 後 5～15 分鐘觸發，最遲 45 分鐘內，避免跨入下一個時段。工作開始排隊的時間用來辨識時段，之後等待 runner 不改變歸屬。 明確加入的外部觸發若早於下一個時段最多 3 分鐘，歸入下一個時段；GitHub cron 和人工維護不變。正式交付只用預設生產參數；強制重跑、日期、補抓、其他市場或試跑等維護模式請用 `delivery=false`。API 查不到執行狀態時，正式交付不發布。

**首次切換：** 請在不撞排程的時段合併，等 `main` 接受新輸入後、下一個排程開始前，更新既有 Daily、兩筆 MOPS（若還用 GCP，同步更新）的請求 Body。兩個步驟間，舊的 `{"ref":"main"}` 請求仍會跑，但屬於人工模式，不會去重或留下交付收據。Actions 無法分辨舊的無輸入請求和人工操作，不要在切換期間依賴去重。

## MOPS 損益回補的外部排程（台灣時間 01:23、04:23）

在 [cron-job.org](https://cron-job.org/en/) 建兩個每日排程，時區都選 `Asia/Taipei`，分別在 **01:23**、**04:23** 觸發。兩個排程的 HTTP 設定相同：

- 方法／網址：`POST https://api.github.com/repos/wudn9922/my-stock-screener/actions/workflows/fundamentals.yml/dispatches`
- Headers：`Authorization: Bearer <GITHUB_TOKEN>`、`Accept: application/vnd.github+json`、`Content-Type: application/json`、`X-GitHub-Api-Version: 2022-11-28`
- Body：`{"ref":"main","inputs":{"delivery":"true"}}`，走 `fundamentals.yml` 的預設輸入。
- Token 權限同上：fine-grained token 只選 `my-stock-screener`，僅授予 **Actions → Read and write**；不要把 token 寫進 repo 或公開的執行紀錄。見 [GitHub API 說明](https://docs.github.com/en/rest/actions/workflows?apiVersion=2022-11-28#create-a-workflow-dispatch-event)。

驗證時，先看 cron-job.org 執行紀錄是否收到 HTTP 2xx，再到 [Official Fundamentals (TW / US)](https://github.com/wudn9922/my-stock-screener/actions/workflows/fundamentals.yml) 核對兩筆 `workflow_dispatch`、分支 `main` 與觸發時間。在各筆 Actions 紀錄檢查 `Backfill Taiwan income statement gaps (MOPS)` 是否實際執行或略過；收到 2xx 只代表 GitHub 接受觸發。回補仍須在台灣 **00:00–07:59** 內實際開始，且該輪台股官方抓取成功、MOPS 連線正常。既有 03:37 的 GitHub 排程保留。

## 環境變數

見 `.env.example`。

Cloud Scheduler 呼叫突破監控 `/run` 時，需在 HTTP headers 加上 `X-Run-Token`，值與 `RUN_TOKEN` 相同。

## 系統故障與資料未更新通知

正式 workflow 的失敗、取消與部分步驟失敗統一使用 `DISCORD_WEBHOOK_URL1`；Discord 不可用才退回原 LINE 故障通知。每日報告的正常 LINE 推播與價格警示通道維持原流程。每日另依已發布交易日曆檢查封存、警示、寬度、突破與全市場資料日期，提供同日去重與恢復通知。工作清單、權限、啟用順序與限制見 [操作說明](docs/SYSTEM_FAILURE_NOTICES.md)。

## 成交股數篩選

每日行情更新不設成交股數門檻，低成交量與零成交量股票仍會更新 CSV。
台股依上市／上櫃股票清單更新，美股每日掃描清單維持 S&P 500；全市場資料另由既有 workflow 更新。
每日 LINE 報告的「台股-全市場潛伏」（`tw_all`）則在資料更新完成後，
依最新一根日 K 同時套用三個條件：收盤價在 20 日均線（MA20）的 −2%～+1% 之間、成交量至少 100 萬股、
MA20 上彎（今日 MA20 高於 5 根前的 MA20，與選股頁指標 `ma20Slope5` 同定義）。
清單依 RS 百分位由高到低排序，沒有 RS 百分位的股票排最後，同百分位者依成交量由大到小；
低量與 MA20 未上彎的股票仍會下載及更新，並保留於全市場選股資料，只是不列入這份 LINE 報告清單。
美股 S&P 500 的 MA20 報告清單（`us_all`）維持原條件：收盤價在 MA20 的 −2%～+1% 之間，不設成交股數門檻，
也不要求 MA20 上彎，依成交量由大到小排序。

選股頁開啟「篩選條件 → 每日成交股數」即可設定下限，預設不限。
提供 10 萬、50 萬、100 萬、500 萬、1,000 萬股快選，也可輸入自訂整數股數。
台美股均以「股」計算（台股 1 張＝1,000 股），條件包含等於門檻的股票。
留白、輸入 0 或清除條件可恢復不限；條件依市場記住，也會包含於分享網址。

## 日 K 缺漏檢查與回補

執行 `python scripts/backfill_ohlcv.py` 比對 `data/*.csv` 與原始來源，
加上 `--apply` 寫入回補結果；可用 `--symbols AAPL 2330.TW` 限定股票。
一般股票使用 Yahoo 未調整日 K，`^TWOII` 使用 TPEx 官方指數與成交量資料。
檢查範圍從各檔最早日期到最近已收盤日期；空檔查最近 400 天。
只新增來源確實提供的完整資料列，或修復既有列的無效欄位，保留有效數值與零成交量。
不以其他股票的交易日期推算缺值，不補造休市或停牌資料，也不截短既有歷史。

逐檔結果、缺漏日期與來源錯誤記錄在 `docs/report/ohlcv-backfill.json`。
原檔備份與來源快取保存在 `.cache/kline-backfill/`，路徑記錄於報告中。
中斷後可用 `--apply --resume` 保留已完成結果，繼續未完成或失敗的股票。
同一查詢會重用來源快取；需要重新向來源確認時，先移走 `source/` 快取目錄。
任一來源查詢失敗時，程式完成其他股票後以非零狀態結束，該檔保留原狀。

## Atlas 研究終端

Atlas 也整合參數控制台：`atlas/?page=console` 可管理原有均線參數與多組條件／手動清單，選股頁可保存篩選策略。財報支援季度與下方同業比較，題材頁提供輪動追蹤，頁尾提供資料健康總覽。
清單的 Supabase 同步、每日歷史收集及突破監控啟用仍需部署資料表與服務；操作與未完成部署事項見 [整合說明](atlas/docs/UNIFIED_CONSOLE.md)。

Atlas 是內嵌在每日報告裡的研究工具（Vite/React，原始碼在 `atlas/`），提供畫圖、技術指標、財報與回測。
詳細更新紀錄見 [atlas/docs/CHANGELOG.md](atlas/docs/CHANGELOG.md)。

- 網址：<https://wudn9922.github.io/my-stock-screener/atlas/>
- 指定個股與週期：`atlas/?symbol=<代號>&tf=<週期>`，例如 `atlas/?symbol=2330.TW&tf=1D`、`atlas/?symbol=%5EGSPC&tf=1W`
  - 代號使用 Yahoo 格式：`2330.TW`、`6488.TWO`、`NVDA`、`BRK-B`、`^TWII`、`^GSPC`
  - 週期：`5m`、`15m`、`30m`、`1H`、`1D`、`1W`、`1M`（每日快照目前只產生 `1D`、`1W`、`1M`）
- 報告頁入口：
  - 每張圖表右上角的「🔬 Atlas」：以全螢幕浮層開啟該檔（日 K → `1D`、週 K → `1W`），全市場分頁也有
  - 頁面上方的「🔬 Atlas 研究終端」區塊：不指定代號直接開啟
  - 浮層右上角「在新分頁開啟」：LINE App 內會改用外部瀏覽器開啟

### 更新流程

1. `Daily Stock Screener`（`schedule.yml`）成功產生報告後，自動觸發 `Atlas Research Terminal`（`.github/workflows/atlas.yml`）。
2. Atlas workflow：`npm ci` → `npm test` → 依 Supabase 群組產生股票清單 → 抓取 Yahoo 行情快照（1D / 1W / 1M）→ 抓取 SEC 財報 → `npm run build:pages` → 以建置結果取代 `docs/atlas/` 並提交。
3. 行情或財報抓取失敗時，沿用上次部署在 `docs/atlas/` 的資料；財報失敗不會阻擋部署，行情失敗會在部署後把 workflow 標成失敗以便察覺。
4. 兩個 workflow 使用不同的 concurrency 群組（避免 Atlas 排隊時擠掉每日報告），同時推送時會自動 `pull --rebase` 後重試。

手動更新：GitHub → Actions → `Atlas Research Terminal` → **Run workflow**（分支選 `main`）。
修改 `atlas/` 底下的檔案並推到 `main` 也會自動重新建置。

需要的設定（與每日報告共用）：Secrets `SUPABASE_URL`、`SUPABASE_ANON_KEY`、`SUPABASE_USER_ID`；
可選 Variable `SEC_USER_AGENT`（SEC 要求的聯絡資訊，未設定時使用預設值）。

### 建議均線、LINE 熱門美股與單檔 K 線更新

- 建議均線涵蓋台美股全市場（約 7,200 檔），由 `MA Recommendations` 在每月 2 日台灣時間約 15:17 分批重算：每月重算三分之一（依月份輪流），每檔每 3 個月更新一次；還沒有建議的新股每次另外最多補 1,500 檔。保留手動執行入口（可指定分批或 all）；失敗的股票沿用上次成功結果。
- 「選股」頁的美股列在「全市場」旁新增「LINE 熱門」群組，顯示 LINE 財經報告使用的最多五檔熱門美股，預設保持 LINE 排序。列資料來自美股全市場名單，沿用欄位、排序、篩選及 K 線入口；不在全市場名單中的代號保留為未符合列。可將目前代號與篩選存為手動自選清單。清單在 LINE 推播成功後寫入 `docs/report/trending-stocks.json`，經 daily owner 發佈；抓取失敗保留上次清單與原始時間，抓取日（台北時區）早於最新報告日即顯示舊資料提示，並列出抓取及推播時間；缺漏或格式無效時，群組保留並顯示「LINE 熱門美股清單尚未產生」。合併後需等下一次每日報告成功執行才會產生首份清單。
- 個股圖表右上方「更新 K 線」只重抓目前股票與所選週期，略過本機／HTTP 快取。週 K、月 K 會同時讀取該股票日 K 以校驗當期資料，不會更新其他股票或觸發全市場掃描。更新保留畫線、指標及視圖；失敗保留原圖，切換股票／週期時取消舊更新。
- 更新取得的是來源當下提供的最新資料；Yahoo 仍是延遲行情，官方靜態指數仍是每日收盤資料，並非交易所即時串流。

### 資料限制

- 行情為 Yahoo 的**延遲資料**；每日更新與個股「更新 K 線」均不保證交易所即時報價。
- 財報：美股來自 SEC EDGAR companyfacts 與 Yahoo Finance；台股財報（損益表、資產負債表、現金流量表）來自 FinMind 的官方期別，Yahoo 每日只補空值與較新期別，不覆蓋 FinMind 的值。
- Atlas 個人資料依經授權的 LINE 帳號分為 none（僅記憶體）、device（帳號範圍的本機瀏覽器資料）及 cloud（既有 Supabase 同步）；訪客不會持久保存。已授權 device/cloud 帳號可在 Atlas 控制台明確匯入舊瀏覽器設定。清除瀏覽器資料會刪除本機資料；報告頁原有水平線段的 Supabase 同步不受影響。詳見 [帳號保存權限與匯入](docs/ACCOUNT_STORAGE_PERMISSIONS.md)。

### 永久 K 線目錄

`kline-archive` 的小型 `manifest.json` 僅保留市場總覽；逐檔的日期、年度 rows／bytes／SHA-256 改存 `index/{tw|us|global}/{URL 編碼代號}.json`，沒有資料變化的索引不重寫。CSV、索引及歷史稽核由同一個驗證器核對。五年範圍、檔名／HTTP 編碼、唯讀試跑與 Git 歷史容量估計見 [KLINE_ARCHIVE_EXPANSION.md](docs/KLINE_ARCHIVE_EXPANSION.md)。正式補檔仍由維護者執行。

### 市場風險警示資料

| 資料 | 產生器／來源 | 保存與限制 |
|---|---|---|
| `docs/report/market-warnings.json` | `scripts/build_market_warnings.py`；完整市場 cache＋Yahoo 指數日線／唯讀封存備援（SOX量用SOXX，source meta） | universe owner／generated；三年日期序列，歷史不足保留 null；單市場指數失敗明示保留／無資料，兩市場失敗保留整份舊檔 |
| `docs/report/breakout-warning.json` | `scripts/build_breakout_warning.py`；唯讀 kline-archive 全名單日線（約晚一個交易日） | universe owner／generated；單市場失敗保留舊市場資料，兩市場都失敗不寫檔 |
| `docs/report/market-closures.json` | XTAI／XNYS＋全市場快照；正量 ≥5%／50檔優先保留，交易日須指數缺列且 ≥95% 零量平盤才判臨時休市 | universe owner／generated；只排除已證實休市，資料缺漏列為 missing-session-data；[判定與限制](docs/MARKET_CLOSURES.md) |
| `docs/research-verification/market-data-gaps-20261106.json` | `scripts/scan_market_data_gaps.py` 唯讀封存；2021起交易日缺主要指數或 >50%普通股缺列 | 審查用報告，分列既有範圍內缺口與最新收盤待封存，附檔數／官方佐證；不自動補檔或修改archive |
| `docs/report/market-warnings-log.csv` | 每市場、每資料日首次燈號與數值 | main durable record；只追加，禁止覆寫或截短；包含門檻 SHA-256 |
| `docs/report/breakouts.json` 的波段新口徑 | 原 ATR 波段偵測＋首次／更高高點／合格收盤，四種判定同箱型、20EMA（市場警示燈號用完整五日守住） | 每週六（台北）計算；asOf 達 7 日補跑；每月同口徑重算、每 20 日保留快照；箱型、20EMA不變 |

多頭末期警示是風險提示，不能預測修正時點，不是買賣訊號；現行名單含存活者偏差。原320根快取尚不足400個突破家數有效值，首次執行的背離門檻會缺值，之後依已觀察序列累積。定義、門檻、追加保護與已知限制見 [MARKET_WARNINGS.md](atlas/docs/MARKET_WARNINGS.md)。

突破達成率警示：全市場突破（卡片口徑、固定五日守住）成功率跌到自己近兩年 P10 以下時亮燈；只顯示 2021–2026 回測中有警示價值的口徑（美股波段前高、美股與台股突破20EMA）。亮燈後 40 個交易日內大盤跌 7% 以上的比例約為任一天的兩倍，但之後報酬並未較差，樣本少且集中在 2022 年，只是風險提示。
