# Atlas 清單合併：分階段核對

本次只做第 1 階段。通知 v2 在遷移及比對完成前不得啟用；不執行 SQL，不寫現有設定，不改畫面、既有收件對象或指數通知。

| 現有讀取端 | 本次及後續做法 |
| --- | --- |
| 日報及保留守門：`main.py`、`group_config.py`、`custom_groups.py`、`report_json.py`、`report_universe.py` | 先不變。第 4 階段由清單成員聯集供給資料，過渡時映射原固定及自訂區塊 key、順序、未匹配及 `retain_count` 守門；股票覆蓋不能縮小。 |
| 日報讀者：Atlas Site／routes、選股、財報、資料狀態、report schema、歷史相關頁 | 先維持原 report groups 契約及 URL；第 4 階段有同等測試後才切換。 |
| `breakout_alert`：`supabase_store.py`、`list_notifications.py`、`runner.py`、`breakout_engine.py`、`drawing_alerts.py`、`cache_query.py` | 第 1 階段加 v2 但保持舊 `all/custom`、group/watchlist keys、`monitorBreakouts`、群組 MA fallback、既有去重及通知狀態。新通知需要有效清單及型別、未 mute、真實自設 MA／畫線；規則清單按交易日；指數不受影響。 |
| 產出、歷史、選股：`build_screener_history.py`、`build_signal_outcomes.py`、`build_market_extras.py`；`build_breakouts.py`、`build_breakout_warning.py`、`build_stock_digest.py`、`backfill_kline_archive.py`；Atlas `screener-symbols.mjs`、`refresh-watchlists.ts` | 前三者讀日報區塊，過渡保留 keys；中間四者主要讀市場 universe／封存，不把同名變數當分組，切換時重核覆蓋；後兩者是實際股票讀取／監控參數消費者，維持每檔股票單列和現有參數來源。 |
| `user-settings` 的 `groups.*`、`stocks.*`、`alerts.settings.*`、`watchlists.*`，以及 `monitor-signals` | 相容讀取 v1，舊客戶端仍取舊設定，不覆蓋 v2 或默默切換；新 CRUD／遷移第 2 階段才做。 |
| Atlas `unifiedLists.ts`、`listActions.ts`、`alertSettings.ts`、`ListManager.tsx`、`ParameterConsole.tsx`、`ConsolePage.tsx`、`watchlists/*`、裝置收藏 | 第 3 階段才切畫面。自訂清單可混台美股、規則清單仍需市場；選股頁用既有條件及清單 ID 進出，只寫回原清單，不重構。 |
| `my-stock-liff`、`my-stock-backend` 根目錄 `index.html` | LIFF 11/18 快照已封存，原型標註停用，未見分組 API；不能由此證明零流量。Backend 仍有 Pages 與 `groups.list/delete`、`stocks.list`、`group_id` 行為，若仍使用，第 4 階段需另改清單 API；本 repo 不改兩個外部專案。 |

第 2 階段用可重跑且可先乾跑的複製，保留原表、ID 映射及成員順序；收藏單獨一份、預設關通知，雲端與本機各自保留。先比對每檔實際生效 MA／清單規則及 legacy all 可能發給非清單畫線的行為；無法無損對照就不啟用，不猜 fallback 或開收藏通知。舊 `stocks` 單列原則不變，所有新增 SQL 另給人工執行與舊版回退。只讀彙總既有自選與自訂分組最多合計 7 份，加 6 個固定分組和收藏保守估計 14；目前保留 30／500，遷移前再核對舊資料歸屬。

第 3 階段切畫面；第 4 階段再切日報及清理舊前端。每一階段獨立對 main 開 PR，不刪除舊表。
