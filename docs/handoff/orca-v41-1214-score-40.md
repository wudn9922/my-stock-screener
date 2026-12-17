# 交接：orca-v41-1214 score 設 40，啟用 lower-score 取代（先行版）

## 背景
- Route `orca-v41-1214`（`deepseek/deepseek-v4.1-flash-1214-free`，OrcaRouter 免費，額度 10 RPM / 500 RPD）在 `config/conservative-pe-routes.json` levels 目前只有 `[{"effort": "high", "score": null}]`，score null 使 lower-score 替換 planned 一直為 0。
- missing 已清到只剩 12 檔無近期公開證據者（2026-12-17），下一步是取代低分模型寫的報告。
- max 實測出現 429（owner 2026-12-17 回報），先不走 max。

## 需求（owner 2026-12-17 指示）
- `orca-v41-1214` high level score 由 null 改為 **40**（owner 假設值，sources 註明非 AA 實測；AA max 為 41，high 無分數）。
- 改完 lower-score 替換應取代 37 分以下（差至少 3 分）模型的報告。
- 補/更新測試：registry 驗證、selection 選到 lower-score 目標、費用檢查不放寬（回報有收費仍拒絕）。
- max 若日後實測可用，再另行登記 max score 41。

## 注意
- 不要改其他 route score。本 PR 只是交接，實作另開 PR；Muse 不自行合併。
