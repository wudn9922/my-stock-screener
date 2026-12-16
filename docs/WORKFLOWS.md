# GitHub Actions workflow 對照表

排程以 UTC cron 表示，括號內是台灣時間（UTC+8）。「手動」指 `workflow_dispatch`。「失敗通知」欄記錄是否直接呼叫 [`notify-failure.yml`](../.github/workflows/notify-failure.yml)，通知規則與備援機制見 [系統故障與資料未更新通知](SYSTEM_FAILURE_NOTICES.md)。

## 外部排程抵達狀態

資料狀態頁用 Actions 唯讀紀錄顯示每支支援 `delivery` 的 workflow 最近一次明確加入的外部觸發時間、最後一筆成功收據時段。對已設定外部觸發的流程，每個固定時間各檢查最近一次已過 90 分鐘的時段（同一 cron 有多個時間也分開判定）；只有找不到該時段的外部觸發和 GitHub cron 收據，才顯示「外部觸發未抵達」。同夜 04:23 外部觸發亦可涵蓋 Official Fundamentals 的 03:37 GitHub 備援；01:23 與 04:23 仍各跑自己的外部時段。

抵達不表示發布成功；驗證開始前的標記可以認出後來失敗或去重的外部觸發。GitHub 排程仍排隊／執行中而未取得收據時，該時段是「無法判定」，不報未抵達；不會抹掉其他已確定未抵達的時段。Actions API 不可用、外部 dispatch 仍排隊且無法辨識輸入、或近期紀錄不足時，也不據此通知。每日 watchdog 只針對已設定外部排程的 11 支 workflow 合併提示，依台灣日期最多一則，沿用 Discord／LINE fallback，純 GitHub 排程沒有對應的外部抵達要求，照常監看排程與收據，不顯示或通知「外部觸發未抵達」。

## 核心每日管線

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`schedule.yml`](../.github/workflows/schedule.yml) | Daily Stock Screener | 核心每日管線 | cron `47 8 * * 0-5`（週日～週五 16:47，備援）；手動（外部排程於同日 17:00 呼叫） | 更新行情、產生每日選股報告並推播 LINE。 | 是 |
| [`schedule-us-saturday.yml`](../.github/workflows/schedule-us-saturday.yml) | Saturday US Screener | 核心每日管線 | cron `47 8 * * 6`（週六 16:47）；手動預設不發布 | generated 模式只更新美股選股和題材，不觸發台股後續工作。 | 是 |
| [`atlas.yml`](../.github/workflows/atlas.yml) | Atlas Research Terminal | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；push `main` 的 `atlas/**`、`.github/workflows/atlas.yml`；手動 | 更新 Atlas 研究資料並建置 Atlas 與 LIFF 頁面。 | 是 |
| [`universe-full.yml`](../.github/workflows/universe-full.yml) | Full-Market Universe | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；cron `17 3 * * 1-6`（週一～週六 11:17）；手動 | 更新台美股全市場掃描與市場寬度，並追加已收盤日 K 至永久封存。 | 是 |
| [`nightly-market-slices.yml`](../.github/workflows/nightly-market-slices.yml) | Refresh nightly market indicators | 核心每日管線 | `workflow_run`：晚間 Full-Market Universe 成功，且同批台股輸入已發布 | 依同一次全市場執行的資料更新台股寬度、突破警示和 RS 百分位，不重做日報、不重送日報推播。結果列於資料狀態。 | 是（僅故障） |
| [`financials.yml`](../.github/workflows/financials.yml) | Financial Statement History | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；手動 | 更新財報歷史與選股用 EPS、營收年增率。 | 是 |
| [`fundamentals.yml`](../.github/workflows/fundamentals.yml) | Official Fundamentals (TW / US) | 核心每日管線 | `workflow_run`：Financial Statement History 完成；cron `37 19 * * *`（每日 03:37，UTC 隔日）；手動；外部 `workflow_dispatch`（台灣 01:23、04:23） | 補齊台美股官方基本面資料並更新選股成長指標；同夜 04:23 外部觸發已成功交付時，延遲的 03:37 備援會略過，01:23／04:23 各自獨立。MOPS 歷史損益回補僅台灣 00:00–07:59，官方有 POST 才先冷卻 120–180 秒、後續 POST 間隔 15–20 秒，被拒等待 90 秒重試一次（600 秒／20 次 POST 上限）。 | 是 |
| [`themes-tw.yml`](../.github/workflows/themes-tw.yml) | Taiwan Theme Rotation | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；手動 | 更新台股題材輪動資料。 | 是 |
| [`data-status.yml`](../.github/workflows/data-status.yml) | Data status | 核心每日管線 | `workflow_run`：`main` 的 Daily Stock Screener、Full-Market Universe、Taiwan Theme Rotation、Taiwan Chips、Research public data、US SEC insider purchases、Refresh nightly market indicators 完成；cron `35 0 * * *`、`35 10 * * *`、`35 15 * * *`（每日 08:35、18:35、23:35）；手動 | 發布資料健康清單；同一分鐘完成的上游工作合併檢查。既有定期產業輪動比較與選股歷史快照保留。 | 是 |
| [`generated-pages.yml`](../.github/workflows/generated-pages.yml) | Deploy assembled Pages | 核心每日管線 | push `main` 或 `generated`（無路徑篩選）；手動；`workflow_call`；`workflow_run`：[下列上游完成](#pages-組裝的上游) | 組裝 `main` 與 `generated` 的內容並部署 GitHub Pages。 | 是 |
| [`daily-watchdog.yml`](../.github/workflows/daily-watchdog.yml) | Daily Report Watchdog | 核心每日管線 | cron `23 17 * * *`（每日 01:23，UTC 隔日）；手動 | 檢查上一期每日報告與已收盤市場資料的日期，發送未更新或恢復通知。 | 是 |

### 排程新鮮度

資料狀態列出每個 GitHub cron 工作流程最近一次成功完成的時間。預期間隔使用最近成功時間前後兩個 GitHub 排程時點的間距，所以不把預定的週末或跨月份間隔誤報。距成功時間超過 1.5 倍間隔標為延遲、超過 3 倍標為缺少；Actions API 無回應則標為無法確認。手動或外部成功觸發仍可刷新「最近成功」時間，但不另作 GitHub cron 時點。執行成功不等於所有來源都更新，仍應另看資料來源狀態。

### 資料狀態歷史

`generated` 分支的 `docs/report/data-status-history.jsonl` 與 `data-status.json` 同由 `status` 發布，不影響 Atlas 畫面。每行是一次公開觀測：`observedAt` 為 UTC 觀測時間，`kind` 為 `source` 或 `workflow`，`id` 為資料源 ID 或工作流程檔名，`status` 為資料源健康狀態或工作流程最新結果，`reasonCode` 是固定的原因代碼（如 `upstream-retained`、`runs-unavailable`、`schedule-late`）。`lastSuccessAt` 是觀測時已知的最近成功；資料源使用通過檢查的產出時間；有獨立來源狀態的資料（例如籌碼快照）使用該來源的有效資料日，不拿整包更新時間充當各來源的成功時間。工作流程使用 Actions 成功時間。不明時不猜測（保留前次已知值，否則為 null）；同精度的新觀測不會覆蓋較新的已知成功。

以台北日曆保留今天和前 29 天。同一天同一項目的狀態、原因不變就不新增；若先失敗又恢復，兩次轉換都保留。損毀列略過，歷史檔讀寫失敗只發警告，主要快照仍可發布。歷史不含原始錯誤、請求資料或帳號資訊。

### Pages 組裝的上游

Daily Stock Screener、Saturday US Screener、Atlas Research Terminal、Financial Statement History、Official Fundamentals (TW / US)、Taiwan stock dividends backfill、Full-Market Universe、Refresh nightly market indicators、Data status、Taiwan warrant data、Recalibrate US breadth signals、Research public data、Market trading calendar、US SEC insider purchases、IPO and extended quotes、Taiwan Chips、Taiwan Theme Rotation、Refresh US Rates、MA Recommendations、TW Margin Temperature、Conservative PE AI、Conservative PE ember fill、Conservative PE free fill、Squash generated snapshot。

### 晚間資料狀態的 Pages 交付

在每日報告 → 全市場 → 晚間指標 → 資料狀態這條鏈上，晚間指標完成可先觸發 Pages；狀態快照發布後則直接呼叫同一個可重用的 Pages 工作，不再等待 GitHub 不會派發的第 4 層 `workflow_run`。兩邊沿用同一部署鎖，並在實際部署時讀取最新的 `generated`；不重跑每日報告，也不重送日報通知。

## 定期資料更新

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`breadth-calibration.yml`](../.github/workflows/breadth-calibration.yml) | Recalibrate US breadth signals | 定期資料更新 | cron `0 8 1 1,4,7,10 *`（每季首月 1 日 16:00）；手動 | 重新校準美股市場寬度訊號並檢查樣本與成交覆蓋。 | 是 |
| [`ma-recommendations.yml`](../.github/workflows/ma-recommendations.yml) | MA Recommendations | 定期資料更新 | cron `17 7 2 * *`（每月 2 日 15:17）、`17 7 3 * *`（3 日同時段備援）；手動 | 分批重算股票的建議均線參數。 | 是 |
| [`margin-temperature.yml`](../.github/workflows/margin-temperature.yml) | TW Margin Temperature | 定期資料更新 | cron `30 14 * * 1-5`（週一～週五 22:30）；手動 | 更新台股融資溫度快照。 | 是 |
| [`insider-buys-us.yml`](../.github/workflows/insider-buys-us.yml) | US SEC insider purchases | 定期資料更新 | cron `13 8 * * 2-6`（台灣二至六 16:13）；手動 | 台灣下午在 EDGAR 已完成前一美國工作日索引後，接續讀 Form 4；僅在 90 日窗完整時發布。 | 是 |
| [`market-calendar.yml`](../.github/workflows/market-calendar.yml) | Market trading calendar | 定期資料更新 | cron `20 0 * * *`（每日 08:20）；手動 | 產生並發布未來台美股交易日曆。 | 是 |
| [`market-extras.yml`](../.github/workflows/market-extras.yml) | IPO and extended quotes | 定期資料更新 | cron `41 1 * * 1-6`、`41 12 * * 1-6`、`41 13 * * 1-6`、`41 21 * * 1-6`、`41 22 * * 1-6`（週一～週六 09:41、20:41、21:41，週二～週日 05:41、06:41）；手動 | 在美股交易日更新 IPO 和盤前盤後報價快照。 | 是 |
| [`warrant-data.yml`](../.github/workflows/warrant-data.yml) | Taiwan warrant data | 定期資料更新 | 每日 20:24（台北時間）、手動、PR 驗證 | 讀取 TWSE、TPEx 與 MOPS，按標的產出權證清單。使用 generated 分支的 `warrants` owner 發布。 | 是（發布工作） |
| [`conservative-pe-ai.yml`](../.github/workflows/conservative-pe-ai.yml) | Conservative PE AI | 定期資料更新 | 每日 UTC 03:17、15:43（台北 11:17、23:43）、手動（含 probe）、PR 驗證 | 只在明確啟用時，為符合 W6 的全市場公開財報代號產生市場擔憂情境。 | 是（發布工作） |
| [`conservative-pe-benchmark.yml`](../.github/workflows/conservative-pe-benchmark.yml) | Conservative PE benchmark | 手動檢查 | 僅 main；預設離線規劃，須另確認免費額度才可實測 | 固定四組公開證據；可只確認金鑰狀態，不發布報告、不回寫用量。 | 否 |
| [`conservative-pe-hydrogen-compare.yml`](../.github/workflows/conservative-pe-hydrogen-compare.yml) | Conservative PE paired controls | 手動檢查 | 僅 main；預設離線，須先保留免費額度 | 對照兩組輸出上限；可選用公開憑證加密最終欄位，不發布、不回寫用量。 | 否 |
| [`conservative-pe-muse-compare.yml`](../.github/workflows/conservative-pe-muse-compare.yml) | Conservative PE free effort controls | 手動檢查 | 僅 main；預設離線，實測需免費額度及公開憑證 | 同一公開案例交錯比較思考等級；限流即停止，只加密最終欄位，不發布、不回寫用量。 | 否 |
| [`conservative-pe-ember-fill.yml`](../.github/workflows/conservative-pe-ember-fill.yml) | Conservative PE ember fill | 手動補資料 | 僅 main；擁有者手動並勾選確認 | 用 OpenRouter 免費 meta/muse-ember-1.1:free（推理 max，路線分數 41；限時免費模型，`freeUntil` 為 2026-12-18（擁有者 2026-12-16 估計，UTC 日期當天仍可用，12/19 UTC 起在送出請求前停止））。選檔用共用規則（`scripts/conservative_pe_replacement.py`、路線排名 `config/conservative-pe-routes.json`、AA 快照 `config/conservative-pe-aa-snapshot.json`）：先補沒有的報告，再替換「寫作模型分數低於本路線」或「已 25 天以上沒更新」的報告，依「分數差 + 0.4 × 天數」混合排序，大者優先；同分或較高分路線 25 天內寫的報告、本路線自己 25 天內的報告、符號連結與讀不到的檔案都不替換；送出請求前與寫入前都再確認仍符合。請求逾時（不含 429／5xx 等拒絕）時同一檔改用 high 再試一次，該次也計入呼叫上限，且替換須在 high 等級仍成立（high 分數未知，只剩缺的與過期的報告可重試）；報告記錄實際使用的推理等級 `modelEffort`。輸入 `replace_lower_score`、`replace_stale`（預設開）；舊的 `replace_qwen`、`replace_low_aa` 保留但不再使用。限流或額度用完即停，失敗保留原報告；不動 Gemini 與每日用量帳。 | 是 |
| [`conservative-pe-free-fill.yml`](../.github/workflows/conservative-pe-free-fill.yml) | Conservative PE free fill | 定期資料更新 | 每小時 cron `37 * * * *`（每小時 37 分，只跑 fill、Tencent HY4 Preview、每輪最多 10 檔，跑到台北 2026-12-18 17:00 為止）；僅 main；擁有者手動並勾選確認 | 用 OrcaRouter／Zro 免費的 Tencent HY4 Preview（路線分數 35）或 DeepSeek V4.1 Flash（兩家官網標明是 0910 版、不是 1214，1214 max 的 41 分不適用，路線分數未知；推理 max、輸出 16000、最多等 300 秒）。compare 模式拿幾檔 qwen 報告讓各模型同題作答，存成 artifact 供盲測，不發布；fill 模式用一個模型依共用規則補值與替換：選檔用共用規則（`scripts/conservative_pe_replacement.py`、路線排名 `config/conservative-pe-routes.json`、AA 快照 `config/conservative-pe-aa-snapshot.json`）：先補沒有的報告，再替換「寫作模型分數低於本路線」或「已 25 天以上沒更新」的報告，依「分數差 + 0.4 × 天數」混合排序，大者優先；同分或較高分路線 25 天內寫的報告、本路線自己 25 天內的報告、符號連結與讀不到的檔案都不替換；送出請求前與寫入前都再確認仍符合。逾時時同一檔改用 high 再試一次（計入上限）。失敗保留原報告；不動 Gemini、OpenRouter 與每日用量帳。 | 是 |
| [`conservative-pe-aa-preview.yml`](../.github/workflows/conservative-pe-aa-preview.yml) | Conservative PE AA preview | 手動檢查 | 僅 main；手動 | 只讀 AA 免費 API 與 OpenRouter、OrcaRouter 公開模型清單，列出每條免費路線會用的模型與 AA 分數；不呼叫任何模型、不動每日用量帳。 | 否 |
| [`modelscope-catalog-preview.yml`](../.github/workflows/modelscope-catalog-preview.yml) | ModelScope catalog preview | 手動檢查 | 僅 main；手動 | 用 Actions Secret `MODELSCOPE_API_TOKEN` 只查帳號的模型清單，核對 DeepSeek-V4.1-Flash-1214；不驗證費率、不跑推理、不改保守本益比排程。 | 否 |
| [`conservative-pe-modelscope-fill.yml`](../.github/workflows/conservative-pe-modelscope-fill.yml) | Conservative PE ModelScope fill | 定期資料更新 | `workflow_run`：Conservative PE AI 在 main 完成後（Gemini 先跑；只跟在它的排程或 delivery 時段執行之後，不論成功或失敗；手動、comparison、PR 與已被時段守衛略過的執行不跟）；備援 cron `7 14 * * *`（台北 22:07，有 Conservative PE AI 排隊或執行中就略過）；自動執行固定 `replace_lower_score`、`replace_stale` 開啟、每輪 10 次；僅 main；手動須擁有者勾選確認 | 用既有未啟用付費的 `MODELSCOPE_API_TOKEN`，固定原生 DeepSeek V4.1 Flash 1214。repo 內沒有魔搭對此模型推理等級參數的文件，請求不帶推理等級（`modelEffort` 仍為 `provider-default-unverified`）；路線分數 40 是擁有者 2026-12-16 的明確假設（待程式能確認推理參數再更新），所以會補缺的報告、替換低於 40 分（Qwen、Gemini Flash、HY4 35 等）與 25 天以上沒更新的報告。選檔用共用規則（`scripts/conservative_pe_replacement.py`、路線排名 `config/conservative-pe-routes.json`、AA 快照 `config/conservative-pe-aa-snapshot.json`）：先補沒有的報告，再替換「寫作模型分數低於本路線」或「已 25 天以上沒更新」的報告，依「分數差 + 0.4 × 天數」混合排序，大者優先；同分或較高分路線 25 天內寫的報告、本路線自己 25 天內的報告、符號連結與讀不到的檔案都不替換；送出請求前與寫入前都再確認仍符合。每次 1–10、UTC 每日跨鏈結執行、備援與重跑最多 10 個 Atlas 預約（不是魔搭配額）；首個上游拒絕即停止並遵守 Retry-After。與 ember／free fill 共用並行群組 `conservative-pe-ember-fill`；Conservative PE AI 在另一個群組，靠鏈結與備援的閒置檢查錯開。鏈結執行的 `actor`／`triggering_actor` 沿用上游執行者，另外也檢查上游執行的 actor 都是擁有者。舊輸入 `replace_qwen` 保留但不再使用。只有報告發布成功才呼叫既有 Pages（部分成功也可）；單純預約不部署。 | 是 |
| [`refresh-us-rates.yml`](../.github/workflows/refresh-us-rates.yml) | Refresh US Rates | 定期資料更新 | push `main` 的 `.github/workflows/refresh-us-rates.yml`、`scripts/build_rates.py`、`scripts/rates_analytics.py`、`scripts/rates_config.py`、`tests/test_rates.py`、`scripts/build_bond_research.py`、`tests/test_bond_research.py`、`atlas/data/yield-band-params.json`；手動 | 重建美國公債利率與債券研究報告。 | 是 |
| [`research-data.yml`](../.github/workflows/research-data.yml) | Research public data | 定期資料更新 | cron `23 11 * * 1-5`（週一～週五 19:23）、`23 5 * * 2-6`（週二～週六 13:23）、`23 5 * * 0,1`（週日、週一 13:23，限原生排程）；push `main` 的 `scripts/*research*.py`、`scripts/build_sec_radar.py`、`scripts/build_world_assets.py`、`.github/workflows/research-data.yml`；手動 | 更新法人動向、成交量、警示、全球資產與 SEC 研究資料；週日和週一的原生排程只補上一個已完成的 BTC/USDT UTC 日 K。 | 是 |
| [`tw-chips.yml`](../.github/workflows/tw-chips.yml) | Taiwan Chips | 定期資料更新 | cron `41 11 * * 1-5`（週一～週五 19:41）；手動 | 更新台股籌碼資料，包含外資持股。 | 是 |

## 部署

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`cloud-run.yml`](../.github/workflows/cloud-run.yml) | Deploy Cloud Run (breakout alert) | 部署 | push `main` 的 `breakout_alert/**`、`Dockerfile.breakout`、`Dockerfile.discord-query`、`requirements.txt`、`requirements.discord-query.txt`、`.github/workflows/cloud-run.yml`；手動 | 建置並部署突破監控與 Discord 查詢服務至 Cloud Run。 | 是 |
| [`sinopac-sync.yml`](../.github/workflows/sinopac-sync.yml) | Deploy read-only SinoPac sync | 部署 | push `main` 的 `sinopac_sync/**`、`Dockerfile.sinopac-sync*`、`data/*.TW.csv`、`data/*.TWO.csv`、`scripts/build_market_calendar.py`、`.github/workflows/sinopac-sync.yml`；手動 | 建置並部署永豐唯讀持股同步服務至 Cloud Run。 | 是 |
| [`statement-sync.yml`](../.github/workflows/statement-sync.yml) | Deploy statement sync | 部署 | push `main` 的 `statement_sync/**`、`Dockerfile.statement-sync*`、`.github/workflows/statement-sync.yml`；手動 | 建置並部署 Email 對帳單同步服務至 Cloud Run。 | 是 |
| [`supabase-functions.yml`](../.github/workflows/supabase-functions.yml) | Deploy Supabase Edge Functions | 部署 | push `main` 的 `supabase/functions/market-chart/**`、`supabase/functions/user-settings/**`、`supabase/functions/_shared/**`、`supabase/functions/chart-drawings/**`、`supabase/functions/monitor-signals/**`、`.github/workflows/supabase-functions.yml`；手動 | 部署並檢查行情圖、使用者設定、畫線與監控訊號 Edge Functions。 | 是 |

## PR 驗證

PR 的路徑篩選以各 workflow 連結內的 `on.pull_request.paths` 為準。

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`atlas-review.yml`](../.github/workflows/atlas-review.yml) | Atlas PR verification | PR 驗證 | PR 至 `main`（限定路徑） | 驗證 Atlas 建置、單元與瀏覽器回歸，以及資料和帳戶儲存整合。 | 否 |
| [`failure-notice-review.yml`](../.github/workflows/failure-notice-review.yml) | System notification verification | PR 驗證 | PR（限定路徑） | 離線驗證故障通知、取消通知規則、資料日期與 workflow 對照表一致性。 | 否 |
| [`holdings-principal-review.yml`](../.github/workflows/holdings-principal-review.yml) | Holdings principal review | PR 驗證 | PR 至 `main`（限定持股本金相關路徑） | 稽核帳戶重建路徑，執行相關 Vitest／Edge handler、PostgreSQL、永豐及手機 WebKit 測試並上傳 390px 截圖。 | 否 |
| [`kline-archive-review.yml`](../.github/workflows/kline-archive-review.yml) | Permanent K-line archive verification | PR 驗證 | PR 至 `main`（限定路徑） | 驗證永久日 K 封存格式、追加與修正規則，以及每日追加效能。 | 否 |
| [`research-review.yml`](../.github/workflows/research-review.yml) | Research Python verification | PR 驗證 | PR 至 `main`（限定路徑） | 在隔離環境執行研究資料相關的 Python 測試，並檢查所有 tracked Python 的 Ruff F/E9。 | 否 |
| [`sinopac-sync-test.yml`](../.github/workflows/sinopac-sync-test.yml) | Read-only SinoPac tests | PR 驗證 | PR（限定路徑）；手動 | 用模擬資料驗證永豐唯讀服務、Edge Function 和 Atlas 持股介面。 | 否 |
| [`statement-sync-test.yml`](../.github/workflows/statement-sync-test.yml) | Statement sync tests | PR 驗證 | PR（限定路徑）；手動 | 驗證對帳單解析、同步服務、PostgreSQL 套用邏輯和 Edge Function。 | 否 |
| [`workflow-lint.yml`](../.github/workflows/workflow-lint.yml) | Workflow syntax verification | PR 驗證 | PR 至 `main`、push `main`（`.github/workflows/**`、`.github/actions/**`） | 以固定版本 actionlint 檢查 workflow 語法及 expressions。 | 否 |

## 維護

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`generated-squash.yml`](../.github/workflows/generated-squash.yml) | Squash generated snapshot | 維護 | cron `11 22 * * *`（每日 06:11，UTC 隔日）；手動 | 壓縮 `generated` 分支歷史並保留當前檔案樹。 | 是 |
| [`generated-verify.yml`](../.github/workflows/generated-verify.yml) | Generated storage verification | 維護 | PR 至 `main`（無路徑篩選）；手動 | 驗證產出物分支的儲存規則、Pages 組裝內容與網址。 | 否 |
| [`dependency-audit.yml`](../.github/workflows/dependency-audit.yml) | Dependency vulnerability audit | 維護 | cron `20 3 * * 0`（每週日 11:20 台北）；手動 | 稽核全部 Python requirements 與 Atlas 正式 npm 依賴；Python 已知漏洞（保守）或 npm high 以上漏洞使執行失敗。 | 是 |

## 一次性／手動回補

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`kline-alpaca-us-compare.yml`](../.github/workflows/kline-alpaca-us-compare.yml) | Compare Yahoo and Alpaca US daily bars | 一次性／手動回補 | 手動（限 `main`） | 抽樣比對 Yahoo 與 Alpaca 的美股日 K 並上傳報告，不修改永久資料。 | 是 |
| [`kline-alpaca-us-repair.yml`](../.github/workflows/kline-alpaca-us-repair.yml) | Alpaca US missing daily bars repair | 一次性／手動回補 | 手動（限 `main`） | 預檢 Alpaca 美股缺漏日 K、既有補檔或尺度異常，明確啟用套用且有變更時驗證並原子發布兩份永久資料。 | 是 |
| [`kline-archive-backfill.yml`](../.github/workflows/kline-archive-backfill.yml) | Permanent K-line Backfill | 一次性／手動回補 | 手動 | 從 Yahoo 分批補齊永久日 K 封存缺漏，並保留來源衝突紀錄。 | 是 |
| [`kline-archive-five-years.yml`](../.github/workflows/kline-archive-five-years.yml) | Permanent K-line five-year expansion | 一次性／手動回補 | 手動 | 將永久日 K 封存補至五個完整年度加上當年。 | 是 |
| [`kline-archive-official-repair.yml`](../.github/workflows/kline-archive-official-repair.yml) | Official TW archive repair | 一次性／手動回補 | 手動 | 預檢並選擇是否套用台股官方日 K 補檔、還原或加權指數成交量修正。 | 是 |
| [`kline-archive-tw-gaps.yml`](../.github/workflows/kline-archive-tw-gaps.yml) | Taiwan archive gap recovery | 一次性／手動回補 | 手動（預設僅預檢） | 指定日期區間盤點台股缺漏；每次最多查核四個缺口日期，只補獨立確認有成交且價量基準可比的列。 | 是 |
| [`q4-8k-backfill.yml`](../.github/workflows/q4-8k-backfill.yml) | Q4 EPS from 8-K (manual) | 一次性／手動回補 | 手動 | 診斷或回測 SEC 8-K 盈餘解析，或補齊缺漏的美股第四季 EPS。 | 是 |
| [`tw-stock-dividends.yml`](../.github/workflows/tw-stock-dividends.yml) | Taiwan stock dividends backfill | 一次性／手動回補 | 手動 | 從 FinMind 分批補齊台股股票股利及減資資料。 | 是 |

## 共用 helper

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`scheduled-slot-guard.yml`](../.github/workflows/scheduled-slot-guard.yml) | Scheduled delivery guard | 共用 helper | `workflow_call` | 以 Actions 唯讀紀錄確認該交付時段已發布；不執行發佈。 | 否（呼叫者處理） |
| [`upstream-publication.yml`](../.github/workflows/upstream-publication.yml) | Upstream publication check | 共用 helper | `workflow_call` | 以 Actions 唯讀紀錄確認上游每日報告該次確實發布；被時段防重複略過的延遲排程不再觸發下游重建。 | 否（呼叫者處理） |
| [`notify-failure.yml`](../.github/workflows/notify-failure.yml) | System failure notification helper | 共用 helper | `workflow_call` | 呼叫共用 action 發送 Discord 故障通知，必要時改送 LINE，並保存送達紀錄。 | 否（本身提供通知功能） |
| [`failure-notice-fallback.yml`](../.github/workflows/failure-notice-fallback.yml) | System failure notification fallback | 共用 helper | `workflow_run`：[下列上游完成](#故障通知備援的上游) | 上游失敗、取消或逾時且無送達紀錄時，直接呼叫共用通知 action 補送。 | 否（直接呼叫 action） |

排程工作在原有的寫入鎖內檢查同一交付時段。正常外部觸發必須明確傳入 `delivery: "true"`，成功後才會有可驗證的交付收據；排隊、失敗、其他時段／配方，以及人工執行都不能替該時段作證。既有外部 Daily 和 MOPS 的請求 Body 必須依 [README 切換說明](../README.md#4-讓其他排程加入外部觸發) 更新；兩個外部 MOPS 時段及 GitHub 凌晨備援仍各自計算。

### 故障通知備援的上游

Deploy read-only SinoPac sync、Deploy statement sync、Atlas Research Terminal、Recalibrate US breadth signals、Deploy Cloud Run (breakout alert)、Daily Report Watchdog、Data status、Financial Statement History、Official Fundamentals (TW / US)、Deploy assembled Pages、Squash generated snapshot、Official TW archive repair、Taiwan archive gap recovery、Alpaca US missing daily bars repair、Compare Yahoo and Alpaca US daily bars、Permanent K-line Backfill、Permanent K-line five-year expansion、MA Recommendations、Taiwan stock dividends backfill、Market trading calendar、US SEC insider purchases、IPO and extended quotes、Taiwan warrant data、Conservative PE AI、Conservative PE ember fill、Conservative PE free fill、Conservative PE ModelScope fill、Q4 EPS from 8-K (manual)、Refresh US Rates、Research public data、Daily Stock Screener、Saturday US Screener、Deploy Supabase Edge Functions、Taiwan Theme Rotation、Taiwan Chips、Full-Market Universe、Refresh nightly market indicators、TW Margin Temperature、Dependency vulnerability audit。

### 每日權證清單

`scripts/build_warrants.py` 以台北日期過濾已過最後交易日的契約，採用 TWSE 和 TPEx 彙總主檔的最新履約條件與到期日。TPEx 發行檔用於標的代號與掛牌日。發行商以 MOPS 發行機構的權證清單或個別權證的申請機構欄確認。來源未能核對時保留 `issuer: null`，無法關聯到官方標的代號的契約會記入工作日誌。

每個 `docs/report/warrants/<underlying>.json` 有 `version: 1`、`underlying`、`asOf: {TWSE, TPEx}`（ISO 日期）及 `warrants` 陣列。每筆有 `code`、`symbol`、`name`、`type`（`call` 或 `put`）、`strikePrice`、`exerciseRatio`（每單位權證）、`expiryDate`、`lastTradingDate`、`issuer` 和 `market`（`TWSE` 或 `TPEx`）。履約價、行使比例及無法核對的發行商允許 `null`。

發行來源日期倒退或整批資料無效時，建置會失敗並保留上次發布。此 workflow 在 PR 執行離線測試與 Deno 型別檢查。排程與手動發布沿用 generated 分支及共用故障通知。 [權證報價 API](../supabase/functions/market-chart/README.md)

### 保守本益比 AI 情境

每日排程預設停用。啟用時須同時設 `CONSERVATIVE_PE_AI_ENABLED=1`、`CONSERVATIVE_PE_AI_FREE_TIER=1`。選股只讀 `docs/report/financials/*.json` 的所有檔名，由 W6 selector 決定適用性；超過 600 檔拒絕整次執行。W6 符合其中一項即適用（台美股相同）：最近 10～15 年 EPS 均為正且 ≥70% 年份成長或全在平均值 ±20% 內；或最近 5 年 EPS 均為正、期別連續且逐年成長。2026-12-16 實測 537 檔（台股 164、美股 373；5 年條件新增 123 檔）。美股名稱優先使用已發布的公開 NasdaqTrader 股票目錄（缺漏才用 SEC）；此工作不讀取私有持股或自選清單，也不持有任何 Supabase 金鑰（ADR-031）。每次 AI 請求只含一檔股票的公開名稱、代號、財報及來源。報告與生成分支均公開，股票不再適用時保留舊報告但前端不顯示。

每日 UTC 最多**嘗試 45 檔**，不是保證寫出 45 份報告；`CONSERVATIVE_PE_AI_LIMIT` 只能調低。兩輪（UTC 03:17、15:43）共用同一個 generated 預算和不可重疊的執行群組。第二輪先還原預算，當天股票名額或全部 provider 預算已用完就成功結束，不執行 selector、RSS 或 AI。失敗或略過的股票當天不重試。先重做 prompt 版本低於 3 的舊報告（含沒有版本的舊格式），再做尚未有報告的股票、基期已變更的報告及其他到期報告，避免不合新上限的報告排在數百檔候補之後。基期與 prompt 版本相同的報告重用 14 天，前端 21 天過期。

提供者依 [設定檔](../config/conservative-pe-providers.json) 順序：**Groq Qwen → Gemini Hydrogen → Cloudflare Qwen → Gemini Flash**。12/2 實測 Groq 成功回應最快，Hydrogen 多數 503 很快回來，故兩者優先。Hydrogen timeout 為 60 秒；Flash 保留 180 秒，單次請求若曾超過 100 秒，後續只列最後的候選。Cloudflare 408 不重問同一檔，退還該次本地用量、冷卻並換下一個 provider。其他 5xx／連線／逾時照常有限重試、退還暫時失敗用量，重試耗盡冷卻 5 分鐘，連續 3 檔失敗才停用；429 等非暫時 HTTP 錯誤算用量且本輪停用。回答驗證失敗不重問。每個已嘗試的代號在 stdout 有一行 `stock_result`，列出 written／skipped／failed 及不含原始內容的原因。

每檔和每次實際 POST 前會先發布預算；取消或無法確認結果不退還。各 provider 每日上限不變（依上序 25／18／7／18）；Gemini 另追蹤 Pacific 配額日。Groq 最少間隔 60 秒，估計每次不超過 8,000 tokens、每日保守預留 200K。Cloudflare 退還本地用量仍保留實際請求數；按 6,200 UTF-8 bytes + 128 framing tokens、4,000 輸出 tokens 與 40,909／290,909 neurons/百萬 tokens 估算，7 次約 9,958 neurons。缺金鑰略過，Cloudflare 需 `CLOUDFLARE_API_TOKEN` 與 `CLOUDFLARE_ACCOUNT_ID`。金鑰不能證明帳務層級，請確認未啟用付費，且留意與其他工作共用的官方配額。Google News 至少間隔 2 秒；每日分析只讀本地 10-K 快取，不連 SEC。

手動 `mode=probe` 比較排序前五檔的同一份 prompt（缺公開證據則略過），各模型次數、成功、驗證、耗時、比例與信心只寫 Step Summary，不發布或修改報告/預算。probe 仍耗真正配額，不要在同一 provider 配額窗口重複 probe 或接著正常跑；請在下一配額窗口執行一般模式。常態每次完成的報告先發布，只有嘗試至少 5 檔且失敗比例 >30%，或 job 本身硬錯誤才通知，無近期證據計為略過。

AI 情境採用 W6 同一組適用條件及 EPS 口徑。Google News RSS 僅採用可由標題確認與公司相關的近期財經消息。SEC 10-K 分部營業利益須與基期對應的財報期間及幣別相符，且只用於約束盈餘損失假設。缺少可核對的分部盈餘證據（包括目前的台灣 MOPS 樣本）時保留低信心說明，估值欄留空。程式從基期 EPS 計算情境 EPS，財務頁採用 W6 有日期的可比較日 K 收盤價。報告存放於 `docs/report/conservative-pe/<KEY>.json`，generated owner 為 `conservativePeAi`。個別失敗後仍發布成功報告，超過門檻才發送失敗通知。PR 驗證使用假資料。


#### 補值路線共用排名與替換規則

各補值 workflow（ember、HY4 每小時 free fill、魔搭）仍各自用自己的金鑰、額度與執行條件，但每次執行都讀同一份路線排名 [`config/conservative-pe-routes.json`](../config/conservative-pe-routes.json)（列出每條路線的模型、支援的推理等級（由高到低）、各等級 AA 分數（未知為 null）、是否固定等級、每日上限、用量帳與限時免費的 `freeUntil`）和目前的報告狀態。排名依最高等級分數，同分時 `freeUntil` 較早到期的優先，過期的限時免費路線自動移出且不再送請求。每條路線以最高等級執行；只有確認過推理參數（`reasoning.effort`）的路線在**請求逾時**時，同一檔改用下一個等級再試一次（計入上限，且替換在該等級仍須成立）。
替換規則（`scripts/conservative_pe_replacement.py`）：缺的報告先補（任何路線都可補，不保留給較高排名路線）；既有報告在「寫作模型分數嚴格低於本路線分數」或「已 25 天以上沒更新」時才可替換，依「分數差 + 0.4 × 天數」排序（25 天約等於 10 分）。報告分數依其 `model` 與 `modelEffort` 對照路線排名，否則用 AA 快照，查不到為未知（只會因過期被替換）。魔搭報告的 `provider-default-unverified` 只對應路線排名中魔搭那一級（擁有者假設的 40 分），不借用 AA 快照；OrcaRouter／Zro 的 DeepSeek V4.1 Flash 是 0910 版，分數未知。每日 Gemini/Qwen 管線（`conservative-pe-ai.yml`）已列入排名（固定等級），但選檔仍用自己的規則：缺的、提示版本或基期變動、30 天（`REFRESH_DAYS`，前端顯示期限也依此）以上的報告優先，之後才以即時 AA 排名替換低 3 分以上的報告。

#### 美股營運分部快取（本機手動，每 1～3 個月）

每日 AI 只讀 `docs/report/fundamentals/us-segments.json`，不連 SEC。此檔和 `us-sec.json` 同樣存放於 generated 分支，但由獨立 owner `usSegments` 發布；每日 AI 在分析前已 restore。只在有權限的本機 repo 根目錄執行（需既有 Python 依賴與 Node）：

```sh
python -m pip install requests lxml
npm --prefix atlas ci
(cd atlas && npx esbuild scripts/select-conservative-pe.ts --bundle --platform=node --format=esm --define:import.meta.env='{}' --outfile=/tmp/conservative-pe-selector.mjs)
GENERATED_BRANCH_MODE=1 python scripts/generated_branch.py restore
python scripts/build_us_segments.py --selector /tmp/conservative-pe-selector.mjs --budget 900
```

`SEC_USER_AGENT` 可設定為自己的聯絡資訊，未設定時使用 repo 預設值。遇 403/429 或時間耗盡會停止並保留已完成的快取。檢查輸出後，在 `usSegments` 已納入 `main` 且有發布權限的 checkout 執行 `GENERATED_BRANCH_MODE=1 python scripts/generated_branch.py publish usSegments`。

首次發布前，generated 分支可能還沒有快取，再次 restore 會刪除本機的 `us-segments.json`。若要把已驗證的快取移到合併後的 checkout，先備份到 repo 外，在新的 checkout 完成 restore，再把已驗證的檔案放回原路徑並發布。後續可在同一次 restore 後重跑 builder 以增量更新。只有 accession 和 parser 版本都相同才略過年報下載。快取不提交到 `main`，即時抓取僅於本機執行。

第二版解析會在每筆資料記錄 `parser: 2`，無法採用時記錄 `reason`。營業利益保留在 `facts`，稅前利益、淨利及符合條件的公司自訂利益存於 `alternativeFacts`，並以 `metric` 標記。舊版每日讀取端仍可使用營業利益，其他科目由新版讀取端讀取。
