# GitHub Actions workflow 對照表

下表的 [GitHub 原生排程](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) 均使用 UTC；台北全年為 UTC+8。各列的星期以該地當地日期計，「前日／次日」相對於該列 UTC 日期。需要對照美股時段的工作另列紐約時間，依序為冬令 EST／夏令 EDT；美國切換時間時，UTC 與台北排程不變。這些是預定觸發時間，不保證實際開始或資料發布時間；外部排程走手動入口，另列而不算入 cron。

「手動」指 `workflow_dispatch`。「失敗通知」欄記錄是否直接呼叫 [`notify-failure.yml`](../.github/workflows/notify-failure.yml)，通知規則與備援機制見 [系統故障與資料未更新通知](SYSTEM_FAILURE_NOTICES.md)。

## 外部排程抵達狀態

資料狀態頁用 Actions 唯讀紀錄顯示每支支援 `delivery` 的 workflow 最近一次明確加入的外部觸發時間、最後一筆成功收據時段。對已設定外部觸發的流程，每個固定時間各檢查最近一次已過 90 分鐘的時段（同一 cron 有多個時間也分開判定）；只有找不到該時段的外部觸發和 GitHub cron 收據，才顯示「外部觸發未抵達」。同夜 04:23 外部觸發亦可涵蓋 Official Fundamentals 的 03:37 GitHub 備援；01:23 與 04:23 仍各跑自己的外部時段。

抵達不表示發布成功；驗證開始前的標記可以認出後來失敗或去重的外部觸發。GitHub 排程仍排隊／執行中而未取得收據時，該時段是「無法判定」，不報未抵達；不會抹掉其他已確定未抵達的時段。Actions API 不可用、外部 dispatch 仍排隊且無法辨識輸入、或近期紀錄不足時，也不據此通知。每日 watchdog 只針對已設定外部排程的 11 支 workflow 合併提示，依台灣日期最多一則，沿用 Discord／LINE fallback，純 GitHub 排程沒有對應的外部抵達要求，照常監看排程與收據，不顯示或通知「外部觸發未抵達」。

## 核心每日管線

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`schedule.yml`](../.github/workflows/schedule.yml) | Daily Stock Screener | 核心每日管線 | cron `47 8 * * 0-5`（UTC 週日～週五 08:47 → 台北 16:47；紐約 03:47／04:47，GitHub 備援）；手動（外部排程於同日 17:00 呼叫） | 更新行情、產生每日選股報告並推播 LINE。 | 是 |
| [`schedule-us-saturday.yml`](../.github/workflows/schedule-us-saturday.yml) | Saturday US Screener | 核心每日管線 | cron `47 8 * * 6`（UTC 週六 08:47 → 台北 16:47；紐約 03:47／04:47）；手動預設不發布 | generated 模式只更新美股選股和題材，不觸發台股後續工作。 | 是 |
| [`atlas.yml`](../.github/workflows/atlas.yml) | Atlas Research Terminal | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；push `main` 的 `atlas/**`、`.github/workflows/atlas.yml`；手動 | 更新 Atlas 研究資料並建置 Atlas 與 LIFF 頁面。 | 是 |
| [`universe-full.yml`](../.github/workflows/universe-full.yml) | Full-Market Universe | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；cron `17 3 * * 1-6`（UTC 週一～週六 03:17 → 台北 11:17；紐約 週日～週五（前日） 22:17／23:17）；手動 | 更新台美股全市場掃描與市場寬度，並追加已收盤日 K 至永久封存。 | 是 |
| [`nightly-market-slices.yml`](../.github/workflows/nightly-market-slices.yml) | Refresh nightly market indicators | 核心每日管線 | `workflow_run`：晚間 Full-Market Universe 成功，且同批台股輸入已發布 | 依同一次全市場執行的資料更新台股寬度、突破警示和 RS 百分位，不重做日報、不重送日報推播。結果列於資料狀態。 | 是（僅故障） |
| [`financials.yml`](../.github/workflows/financials.yml) | Financial Statement History | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；手動 | 更新財報歷史與選股用 EPS、營收年增率。 | 是 |
| [`fundamentals.yml`](../.github/workflows/fundamentals.yml) | Official Fundamentals (TW / US) | 核心每日管線 | `workflow_run`：Financial Statement History 完成；cron `37 19 * * *`（UTC 每日 19:37 → 台北 次日 03:37）；手動；外部 `workflow_dispatch`（台灣 01:23、04:23） | 補齊台美股官方基本面資料並更新選股成長指標；同夜 04:23 外部觸發已成功交付時，延遲的 03:37 備援會略過，01:23／04:23 各自獨立。MOPS 歷史損益回補僅台灣 00:00–07:59，官方有 POST 才先冷卻 120–180 秒、後續 POST 間隔 15–20 秒，被拒等待 90 秒重試一次（600 秒／20 次 POST 上限）。 | 是 |
| [`themes-tw.yml`](../.github/workflows/themes-tw.yml) | Taiwan Theme Rotation | 核心每日管線 | `workflow_run`：Daily Stock Screener 完成；手動 | 更新台股題材輪動資料。 | 是 |
| [`data-status.yml`](../.github/workflows/data-status.yml) | Data status | 核心每日管線 | `workflow_run`：`main` 的 Daily Stock Screener、Full-Market Universe、Taiwan Theme Rotation、Taiwan Chips、Research public data、US SEC insider purchases、Refresh nightly market indicators 完成；cron `35 0 * * *`（UTC 每日 00:35 → 台北 08:35）<br>cron `35 10 * * *`（UTC 每日 10:35 → 台北 18:35）<br>cron `35 15 * * *`（UTC 每日 15:35 → 台北 23:35）；手動 | 發布資料健康清單；同一分鐘完成的上游工作合併檢查。既有定期產業輪動比較與選股歷史快照保留。 | 是 |
| [`generated-pages.yml`](../.github/workflows/generated-pages.yml) | Deploy assembled Pages | 核心每日管線 | push `main` 或 `generated`（無路徑篩選）；手動；`workflow_call`；`workflow_run`：[下列上游完成](#pages-組裝的上游) | 組裝 `main` 與 `generated` 的內容並部署 GitHub Pages。 | 是 |
| [`daily-watchdog.yml`](../.github/workflows/daily-watchdog.yml) | Daily Report Watchdog | 核心每日管線 | cron `23 17 * * *`（UTC 每日 17:23 → 台北 次日 01:23）；手動 | 檢查上一期每日報告與已收盤市場資料的日期，發送未更新或恢復通知。 | 是 |
| [`startup-failure-watchdog.yml`](../.github/workflows/startup-failure-watchdog.yml) | Workflow startup failure watchdog | 系統監控 | cron `43 */3 * * *`（每 3 小時一次：UTC 每日 00:43 至 21:43；台北每日 02:43 至 23:43，02:43、05:43 屬 UTC 次日） | 列出主分支尚未進入任何 job 的啟動失敗，按 workflow 與版本驗證通知回執。 | 否（直接呼叫 action） |

### 排程新鮮度

資料狀態列出每個 GitHub cron 工作流程最近一次成功完成的時間。預期間隔使用最近成功時間前後兩個 GitHub 排程時點的間距，所以不把預定的週末或跨月份間隔誤報。距成功時間超過 1.5 倍間隔標為延遲、超過 3 倍標為缺少；Actions API 無回應則標為無法確認。手動或外部成功觸發仍可刷新「最近成功」時間，但不另作 GitHub cron 時點。執行成功不等於所有來源都更新，仍應另看資料來源狀態。

### 資料狀態歷史

`generated` 分支的 `docs/report/data-status-history.jsonl` 與 `data-status.json` 同由 `status` 發布，不影響 Atlas 畫面。每行是一次公開觀測：`observedAt` 為 UTC 觀測時間，`kind` 為 `source` 或 `workflow`，`id` 為資料源 ID 或工作流程檔名，`status` 為資料源健康狀態或工作流程最新結果，`reasonCode` 是固定的原因代碼（如 `upstream-retained`、`runs-unavailable`、`schedule-late`）。`lastSuccessAt` 是觀測時已知的最近成功；資料源使用通過檢查的產出時間；有獨立來源狀態的資料（例如籌碼快照）使用該來源的有效資料日，不拿整包更新時間充當各來源的成功時間。工作流程使用 Actions 成功時間。不明時不猜測（保留前次已知值，否則為 null）；同精度的新觀測不會覆蓋較新的已知成功。

以台北日曆保留今天和前 29 天。同一天同一項目的狀態、原因不變就不新增；若先失敗又恢復，兩次轉換都保留。損毀列略過，歷史檔讀寫失敗只發警告，主要快照仍可發布。歷史不含原始錯誤、請求資料或帳號資訊。

### Pages 組裝的上游

Daily Stock Screener、Saturday US Screener、Atlas Research Terminal、Financial Statement History、Official Fundamentals (TW / US)、Taiwan stock dividends backfill、Full-Market Universe、Refresh nightly market indicators、Data status、Taiwan warrant data、Recalibrate US breadth signals、Research public data、Market trading calendar、US SEC insider purchases、IPO and extended quotes、Taiwan Chips、Taiwan Theme Rotation、Refresh US Rates、MA Recommendations、TW Margin Temperature、Conservative PE AI、Conservative PE ember fill、Conservative PE free fill、Squash generated snapshot。

### 晚間資料狀態的 Pages 交付

在每日報告 → 全市場 → 晚間指標 → 資料狀態這條鏈上，晚間指標完成可先觸發 Pages；狀態快照發布後則直接呼叫同一個可重用的 Pages 工作，不再等待 GitHub 不會派發的第 4 層 `workflow_run`。兩邊沿用同一部署鎖，並在實際部署時讀取最新的 `generated`；不重跑每日報告，也不重送日報通知。

美股公司自報的調整後稀釋 EPS：沿用 `generated-squash.yml` 每日台北 06:11 的自然維護時段，在既有快照工作成功後才逐批讀 SEC 8-K Item 2.02 的 EX-99，每晚最多 150 季、700 次請求、8 分鐘。不改日報、財報或其他發布流程，不新增失敗通知；僅 `adjustedEpsUs` 可發布 `docs/report/adjusted-eps/us.json` 與個股頁用的 `us-view.json`，未列入估值或選股。較早的季度取自 `scripts/adjusted_eps_receipts.json`，與已存財報對不上時不採用。

## 定期資料更新

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`breadth-calibration.yml`](../.github/workflows/breadth-calibration.yml) | Recalibrate US breadth signals | 定期資料更新 | cron `0 8 1 1,4,7,10 *`（UTC 每季首月 1 日 08:00 → 台北 16:00；紐約 03:00／04:00）；手動 | 重新校準美股市場寬度訊號並檢查樣本與成交覆蓋。 | 是 |
| [`ma-recommendations.yml`](../.github/workflows/ma-recommendations.yml) | MA Recommendations | 定期資料更新 | cron `17 7 2 * *`（UTC 每月 2 日 07:17 → 台北 15:17）<br>cron `17 7 3 * *`（UTC 每月 3 日 07:17 → 台北 15:17，備援）；手動 | 分批重算股票的建議均線參數。 | 是 |
| [`margin-temperature.yml`](../.github/workflows/margin-temperature.yml) | TW Margin Temperature | 定期資料更新 | cron `30 14 * * 1-5`（UTC 週一～週五 14:30 → 台北 22:30）；手動 | 更新台股融資溫度與散戶正二買超快照。 | 是 |
| [`insider-buys-us.yml`](../.github/workflows/insider-buys-us.yml) | US SEC insider purchases | 定期資料更新 | cron `13 8 * * 2-6`（UTC 週二～週六 08:13 → 台北 16:13；紐約 03:13／04:13）；手動 | 台灣下午在 EDGAR 已完成前一美國工作日索引後，接續讀 Form 4；按交易日／申報編號續抓；初次可發布有明示涵蓋區間的部分報告，進度另交資料健康總覽；完整交付仍需跑完 90 日窗。 | 是 |
| [`market-calendar.yml`](../.github/workflows/market-calendar.yml) | Market trading calendar | 定期資料更新 | cron `20 0 * * *`（UTC 每日 00:20 → 台北 08:20）；手動 | 產生並發布未來台美股交易日曆。 | 是 |
| [`market-extras.yml`](../.github/workflows/market-extras.yml) | IPO and extended quotes | 定期資料更新 | cron `41 1 * * 2-6`（UTC 週二～週六 01:41 → 台北 09:41；紐約 週一～週五（前日） 20:41／21:41）<br>cron `17 9 * * 1-5`（UTC 週一～週五 09:17 → 台北 17:17；紐約 04:17／05:17，限原生排程）<br>cron `41 12 * * 1-5`（UTC 週一～週五 12:41 → 台北 20:41；紐約 07:41／08:41）<br>cron `41 13 * * 1-5`（UTC 週一～週五 13:41 → 台北 21:41；紐約 08:41／09:41）<br>cron `41 21 * * 1-5`（UTC 週一～週五 21:41 → 台北 週二～週六（次日） 05:41；紐約 16:41／17:41）<br>cron `41 22 * * 1-5`（UTC 週一～週五 22:41 → 台北 週二～週六（次日） 06:41；紐約 17:41／18:41）；手動 | 在美股交易日更新 IPO 和盤前盤後報價快照。 | 是 |
| [`warrant-data.yml`](../.github/workflows/warrant-data.yml) | Taiwan warrant data | 定期資料更新 | cron `24 12 * * 1-5`（UTC 週一～週五 12:24 → 台北 20:24）；手動、PR 驗證 | 讀取 TWSE、TPEx 與 MOPS，按標的產出權證清單。使用 generated 分支的 `warrants` owner 發布。 | 是（發布工作） |
| [`conservative-pe-ai.yml`](../.github/workflows/conservative-pe-ai.yml) | Conservative PE AI | 定期資料更新 | cron `17 3 * * *`（UTC 每日 03:17 → 台北 11:17）<br>cron `17 9 * * *`（UTC 每日 09:17 → 台北 17:17）<br>cron `43 15 * * *`（UTC 每日 15:43 → 台北 23:43）；手動（含 probe）、PR 驗證 | 只在明確啟用時，為符合 W6 的全市場公開財報代號產生市場擔憂情境。缺公司名稱或合法 RSS 無近期公開證據時，代號最多暫緩 3 天再查（Actions 快取，與免費補值的 fill 模式共用，只存代號／原因／日期）；新名稱或已驗證 SEC 引用可提前恢復，RSS 失敗或壞資料不暫緩。 | 是（發布工作） |
| [`conservative-pe-benchmark.yml`](../.github/workflows/conservative-pe-benchmark.yml) | Conservative PE benchmark | 手動檢查 | 僅 main；預設離線規劃，須另確認免費額度才可實測 | 固定四組公開證據；可只確認金鑰狀態，不發布報告、不回寫用量。 | 否 |
| [`conservative-pe-hydrogen-compare.yml`](../.github/workflows/conservative-pe-hydrogen-compare.yml) | Conservative PE paired controls | 手動檢查 | 僅 main；預設離線，須先保留免費額度 | 對照兩組輸出上限；可選用公開憑證加密最終欄位，不發布、不回寫用量。 | 否 |
| [`conservative-pe-muse-compare.yml`](../.github/workflows/conservative-pe-muse-compare.yml) | Conservative PE free effort controls | 手動檢查 | 僅 main；預設離線，實測需免費額度及公開憑證 | 同一公開案例交錯比較思考等級；限流即停止，只加密最終欄位，不發布、不回寫用量。 | 否 |
| [`conservative-pe-ember-fill.yml`](../.github/workflows/conservative-pe-ember-fill.yml) | Conservative PE ember fill | 手動補資料 | 僅 main；擁有者手動並勾選確認 | 用 OpenRouter 免費 meta/muse-ember-1.1:free（推理 max，路線分數 41；限時免費模型，`freeUntil` 為 2026-12-18（擁有者 2026-12-16 估計，UTC 日期當天仍可用，12/19 UTC 起在送出請求前停止））。選檔用共用規則（`scripts/conservative_pe_replacement.py`、路線排名 `config/conservative-pe-routes.json`、AA 快照 `config/conservative-pe-aa-snapshot.json`）：先補沒有的報告，再替換「寫作模型分數低於本路線」或「已 25 天以上沒更新」的報告，依「分數差 + 0.4 × 天數」混合排序，大者優先；同分或較高分路線 25 天內寫的報告、本路線自己 25 天內的報告、符號連結與讀不到的檔案都不替換；送出請求前與寫入前都再確認仍符合。請求逾時（不含 429／5xx 等拒絕）時同一檔改用 high 再試一次，該次也計入呼叫上限，且替換須在 high 等級仍成立（high 分數未知，只剩缺的與過期的報告可重試）；報告記錄實際使用的推理等級 `modelEffort`。輸入 `replace_lower_score`、`replace_stale`（預設開）；舊的 `replace_qwen`、`replace_low_aa` 保留但不再使用。限流或額度用完即停，失敗保留原報告；不動 Gemini 與每日用量帳。 | 是 |
| [`conservative-pe-free-fill.yml`](../.github/workflows/conservative-pe-free-fill.yml) | Conservative PE free fill | 手動資料更新 | 原每小時 37 分排程已於台北 2026-12-18 17:00 到期；只保留 main／擁有者手動入口，`delivery` 仍以每小時 37 分窗口去重、每輪最多 10 次 | 固定 OrcaRouter `deepseek/deepseek-v4.1-flash-1214-free`、high、16,000 tokens、300 秒，先核對官方清單每次 $0，回執只接受相同免費代號。既有 `workflow_dispatch` 交付 `mode=fill, routes=orca-hy4` 相容；非交付的手動 HY4、OrcaRouter 0910、Zro 0910 行為不變。1214 high 分數未知，只補缺值、重做至少 25 天未更新的報告；不冒用其他分數，不改日帳。比較模式只保留答案，不發布。fill 模式（含 `delivery`）與每日分析共用最多 3 天的公開證據暫緩快取；compare 不讀寫。 | 是 |
| [`conservative-pe-orca-1214-probe.yml`](../.github/workflows/conservative-pe-orca-1214-probe.yml) | Conservative PE OrcaRouter 1214 capability probe | 手動檢查 | 僅 main、限擁有者勾選確認、不可重跑 | 僅向已確認零價的 1214 免費別名送一次 Max 小型請求，核對快照與結算。有效推理等級無法由回執證明，視為未驗證；不發布、不改分數或配額帳。 | 否 |
| [`conservative-pe-aa-preview.yml`](../.github/workflows/conservative-pe-aa-preview.yml) | Conservative PE AA preview | 手動檢查 | 僅 main；手動 | 只讀 AA 免費 API 與 OpenRouter、OrcaRouter 公開模型清單，列出每條免費路線會用的模型、實際送出的思考等級及對應的 AA／自測分數（未評分明示）；不呼叫任何模型、不動每日用量帳，SandBase 免費目錄及各帳號額度待常態執行時確認。 | 否 |
| [`refresh-us-rates.yml`](../.github/workflows/refresh-us-rates.yml) | Refresh US Rates | 定期資料更新 | cron `13 1 * * 1-5`（UTC 週一～週五 01:13 → 台北 09:13；紐約 週日～週四（前日） 20:13／21:13）；push `main` 的 `.github/workflows/refresh-us-rates.yml`、`scripts/build_rates.py`、`scripts/rates_analytics.py`、`scripts/rates_config.py`、`tests/test_rates.py`、`scripts/build_bond_research.py`、`tests/test_bond_research.py`、`atlas/data/yield-band-params.json`；手動 | 重建美國公債利率與債券研究報告。 | 是 |
| [`research-data.yml`](../.github/workflows/research-data.yml) | Research public data | 定期資料更新 | cron `23 11 * * 1-5`（UTC 週一～週五 11:23 → 台北 19:23；紐約 06:23／07:23）<br>cron `23 5 * * 2-6`（UTC 週二～週六 05:23 → 台北 13:23；紐約 00:23／01:23）<br>cron `23 9 * * 2-6`（UTC 週二～週六 09:23 → 台北 17:23；紐約 04:23／05:23，SEC 補充更新）<br>cron `23 5 * * 0,1`（UTC 週日、週一 05:23 → 台北 13:23；紐約 00:23／01:23，限原生排程、僅 BTC）；push `main` 的 `scripts/*research*.py`、`scripts/build_sec_radar.py`、`scripts/build_world_assets.py`、`.github/workflows/research-data.yml`；手動 | 更新法人動向、成交量、警示、全球資產與 SEC 研究資料；週日和週一的原生排程只補上一個已完成的 BTC/USDT UTC 日 K。 | 是 |
| [`tw-chips.yml`](../.github/workflows/tw-chips.yml) | Taiwan Chips | 定期資料更新 | cron `41 11 * * 1-5`（UTC 週一～週五 11:41 → 台北 19:41）；手動 | 更新台股籌碼資料，包含外資持股。 | 是 |

## 部署

| 檔名 | 名稱 | 分類 | 觸發方式 | 用途 | 失敗通知 |
|---|---|---|---|---|---|
| [`cloud-run.yml`](../.github/workflows/cloud-run.yml) | Deploy Cloud Run (breakout alert) | 部署 | push `main` 的 `breakout_alert/**`、`Dockerfile.breakout`、`requirements.txt`、`.github/workflows/cloud-run.yml`；手動 | 建置並部署突破監控服務至 Cloud Run。 | 是 |
| [`sinopac-sync.yml`](../.github/workflows/sinopac-sync.yml) | Deploy read-only SinoPac sync | 部署 | push `main` 的 `sinopac_sync/**`、`Dockerfile.sinopac-sync*`、`data/*.TW.csv`、`data/*.TWO.csv`、`scripts/build_market_calendar.py`、`.github/workflows/sinopac-sync.yml`；手動 | 建置並部署永豐唯讀持股同步服務至 Cloud Run。 | 是 |
| [`statement-sync.yml`](../.github/workflows/statement-sync.yml) | Deploy statement sync | 部署 | push `main` 的 `statement_sync/**`、`Dockerfile.statement-sync*`、`.github/workflows/statement-sync.yml`；手動 | 建置並部署 Email 對帳單同步服務至 Cloud Run。 | 是 |
| [`supabase-functions.yml`](../.github/workflows/supabase-functions.yml) | Deploy Supabase Edge Functions | 部署 | push `main` 的 `supabase/functions/market-chart/**`、`supabase/functions/user-settings/**`、`supabase/functions/_shared/**`、`supabase/functions/chart-drawings/**`、`supabase/functions/monitor-signals/**`、`.github/workflows/supabase-functions.yml`；手動 | 部署並檢查行情圖、使用者設定、畫線與監控訊號 Edge Functions；另把已設定的 `GEMINI_API_KEY`、`GROQ_API_KEY` 複製到 Supabase 供交易檢討使用（失敗不影響部署）。`atlas_statement_sync.sql` 只在手動執行並勾選 `apply_statement_sync_sql` 時套用；推送若改到它只會顯示警告。 | 是 |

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
| [`generated-squash.yml`](../.github/workflows/generated-squash.yml) | Squash generated snapshot | 維護 | cron `11 22 * * *`（UTC 每日 22:11 → 台北 次日 06:11）；手動 | 壓縮 `generated` 分支歷史並保留當前檔案樹。 | 是 |
| [`generated-verify.yml`](../.github/workflows/generated-verify.yml) | Generated storage verification | 維護 | PR 至 `main`（無路徑篩選）；手動 | 驗證產出物分支的儲存規則、Pages 組裝內容與網址。 | 否 |
| [`dependency-audit.yml`](../.github/workflows/dependency-audit.yml) | Dependency vulnerability audit | 維護 | cron `20 3 * * 0`（UTC 週日 03:20 → 台北 11:20）；手動 | 稽核全部 Python requirements 與 Atlas 正式 npm 依賴；Python 已知漏洞（保守）或 npm high 以上漏洞使執行失敗。 | 是 |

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

Deploy read-only SinoPac sync、Deploy statement sync、Atlas Research Terminal、Recalibrate US breadth signals、Deploy Cloud Run (breakout alert)、Daily Report Watchdog、Workflow startup failure watchdog、Data status、Financial Statement History、Official Fundamentals (TW / US)、Deploy assembled Pages、Squash generated snapshot、Official TW archive repair、Taiwan archive gap recovery、Alpaca US missing daily bars repair、Compare Yahoo and Alpaca US daily bars、Permanent K-line Backfill、Permanent K-line five-year expansion、MA Recommendations、Taiwan stock dividends backfill、Market trading calendar、US SEC insider purchases、IPO and extended quotes、Taiwan warrant data、Conservative PE AI、Conservative PE ember fill、Conservative PE free fill、Q4 EPS from 8-K (manual)、Refresh US Rates、Research public data、Daily Stock Screener、Saturday US Screener、Deploy Supabase Edge Functions、Taiwan Theme Rotation、Taiwan Chips、Full-Market Universe、Refresh nightly market indicators、TW Margin Temperature、Dependency vulnerability audit。

### 每日權證清單

`scripts/build_warrants.py` 以台北日期過濾已過最後交易日的契約，採用 TWSE 和 TPEx 彙總主檔的最新履約條件與到期日。TPEx 發行檔用於標的代號與掛牌日。發行商以 MOPS 發行機構的權證清單或個別權證的申請機構欄確認。來源未能核對時保留 `issuer: null`，無法關聯到官方標的代號的契約會記入工作日誌。

每個 `docs/report/warrants/<underlying>.json` 有 `version: 1`、`underlying`、`asOf: {TWSE, TPEx}`（ISO 日期）及 `warrants` 陣列。每筆有 `code`、`symbol`、`name`、`type`（`call` 或 `put`）、`strikePrice`、`exerciseRatio`（每單位權證）、`expiryDate`、`lastTradingDate`、`issuer` 和 `market`（`TWSE` 或 `TPEx`）。履約價、行使比例及無法核對的發行商允許 `null`。

發行來源日期倒退或整批資料無效時，建置會失敗並保留上次發布。此 workflow 在 PR 執行離線測試與 Deno 型別檢查。排程與手動發布沿用 generated 分支及共用故障通知。 [權證報價 API](../supabase/functions/market-chart/README.md)

### 保守本益比 AI 情境

每日排程預設停用。啟用時須同時設 `CONSERVATIVE_PE_AI_ENABLED=1`、`CONSERVATIVE_PE_AI_FREE_TIER=1`。選股只讀 `docs/report/financials/*.json` 的所有檔名，由 W6 selector 決定適用性；超過 600 檔拒絕整次執行。W6 符合其中一項即適用（台美股相同）：最近 10～15 年 EPS 均為正且 ≥70% 年份成長或全在平均值 ±20% 內；或最近 5 年 EPS 均為正、期別連續且逐年成長。2026-12-16 實測 537 檔（台股 164、美股 373；5 年條件新增 123 檔）。美股名稱優先使用已發布的公開 NasdaqTrader 股票目錄（缺漏才用 SEC）；此工作不讀取私有持股或自選清單，也不持有任何 Supabase 金鑰（ADR-031）。每次 AI 請求只含一檔股票的公開名稱、代號、財報及來源。報告與生成分支均公開，股票不再適用時保留舊報告但前端不顯示。

每日 UTC 最多**嘗試 300 檔**（各家免費額度另有上限，通常先用完），不是保證寫出 45 份報告；`CONSERVATIVE_PE_AI_LIMIT` 只能調低。兩輪（UTC 03:17、15:43）共用同一個 generated 預算和不可重疊的執行群組。第二輪先還原預算，當天股票名額或全部 provider 預算已用完就成功結束，不執行 selector、RSS 或 AI。失敗或略過的股票當天不重試。先重做 prompt 版本低於 3 的舊報告（含沒有版本的舊格式），再做尚未有報告的股票、基期已變更的報告及其他到期報告，避免不合新上限的報告排在數百檔候補之後。基期與 prompt 版本相同的報告重用 14 天，前端 21 天過期。

提供者依 [設定檔](../config/conservative-pe-providers.json) 順序：**Groq Qwen → Gemini Hydrogen → Cloudflare Qwen → Gemini Flash**。12/2 實測 Groq 成功回應最快，Hydrogen 多數 503 很快回來，故兩者優先。每日 Gemini Helium、Hydrogen、Flash 單次最多等 300 秒（受剩餘執行時間限制）；含思考的輸出上限均為 32,768 tokens。Groq、Cloudflare 保留 180 秒；Flash 單次請求若曾超過 100 秒，後續只列最後的候選。Cloudflare 408 不重問同一檔，退還該次本地用量、冷卻並換下一個 provider。每日 Gemini 同檔累計兩次讀取逾時即冷卻換路（不須連續），其餘暫時性失敗最多三次，失敗仍計入各路每日 18 次。其他路線維持既有重試及暫時失敗退還規則；重試耗盡冷卻 5 分鐘，連續 3 檔失敗才停用；429 等非暫時 HTTP 錯誤算用量且本輪停用。回答驗證失敗不重問。每個已嘗試的代號在 stdout 有一行 `stock_result`，列出 written／skipped／failed 及不含原始內容的原因。

每檔和每次實際 POST 前會先發布預算；取消或無法確認結果不退還。各 provider 每日上限不變（依上序 25／18／7／18）；Gemini 另追蹤 Pacific 配額日。Groq 最少間隔 60 秒，估計每次不超過 8,000 tokens、每日保守預留 200K。Cloudflare 退還本地用量仍保留實際請求數；按 6,200 UTF-8 bytes + 128 framing tokens、4,000 輸出 tokens 與 40,909／290,909 neurons/百萬 tokens 估算，7 次約 9,958 neurons。缺金鑰略過，Cloudflare 需 `CLOUDFLARE_API_TOKEN` 與 `CLOUDFLARE_ACCOUNT_ID`。金鑰不能證明帳務層級，請確認未啟用付費，且留意與其他工作共用的官方配額。Google News 至少間隔 2 秒；每日分析只讀本地 10-K 快取，不連 SEC。

手動 `mode=probe` 比較排序前五檔的同一份 prompt（缺公開證據則略過），各模型次數、成功、驗證、耗時、比例與信心只寫 Step Summary，不發布或修改報告/預算。probe 仍耗真正配額，不要在同一 provider 配額窗口重複 probe 或接著正常跑；請在下一配額窗口執行一般模式。常態每次完成的報告先發布，只有嘗試至少 5 檔且失敗比例 >30%，或 job 本身硬錯誤才通知，無近期證據計為略過。

AI 情境採用 W6 同一組適用條件及 EPS 口徑。Google News RSS 僅採用可由標題確認與公司相關的近期財經消息。SEC 10-K 分部營業利益須與基期對應的財報期間及幣別相符，且只用於約束盈餘損失假設。缺少可核對的分部盈餘證據（包括目前的台灣 MOPS 樣本）時保留低信心說明，估值欄留空。程式從基期 EPS 計算情境 EPS，財務頁採用 W6 有日期的可比較日 K 收盤價。報告存放於 `docs/report/conservative-pe/<KEY>.json`，generated owner 為 `conservativePeAi`。個別失敗後仍發布成功報告，超過門檻才發送失敗通知。PR 驗證使用假資料。


#### 補值路線共用排名與替換規則

各補值 workflow（ember、HY4 每小時 free fill）仍各自用自己的金鑰、額度與執行條件，但每次執行都讀同一份路線排名 [`config/conservative-pe-routes.json`](../config/conservative-pe-routes.json)（列出每條路線的模型、支援的推理等級（由高到低）、各等級 AA 分數（未知為 null）、是否固定等級、每日上限、用量帳與限時免費的 `freeUntil`）和目前的報告狀態。排名依最高等級分數，同分時 `freeUntil` 較早到期的優先，過期的限時免費路線自動移出且不再送請求。每條路線以最高等級執行；只有確認過推理參數（`reasoning.effort`）的路線在**請求逾時**時，同一檔改用下一個等級再試一次（計入上限，且替換在該等級仍須成立）。
替換規則（`scripts/conservative_pe_replacement.py`）：缺的報告先補（任何路線都可補，不保留給較高排名路線）；既有報告在「寫作模型分數嚴格低於本路線分數」或「已 25 天以上沒更新」時才可替換，依「分數差 + 0.4 × 天數」排序（25 天約等於 10 分）。報告分數依其 `model` 與 `modelEffort` 對照路線排名，否則用 AA 快照，查不到為未知（只會因過期被替換）。`modelEffort` 為 `provider-default-unverified`（未送推理等級）的報告不借用 AA 快照，分數視為未知；沒有標明版本的 DeepSeek 不借用 1214 分數。每日分析（`conservative-pe-ai.yml`）對 DeepSeek、OpenRouter 與 Gemini 使用最高思考等級（Groq、Cloudflare 因免費額度維持原等級），以實際送出的等級對照 AA；未評分的 Zro／SandBase 仍可補缺值與到期報告。選檔仍用每日規則：缺的、提示版本或基期變動、30 天（`REFRESH_DAYS`，前端顯示期限也依此）以上的報告優先，之後才以即時 AA 排名替換低 3 分以上的報告。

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
