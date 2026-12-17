# 交接：orca-v41-1214 改 max + score 41，直接用取代輪次實測 max

## 背景
- Route `orca-v41-1214`（`deepseek/deepseek-v4.1-flash-1214-free`，OrcaRouter 免費，10 RPM / 500 RPD）levels 目前 `[{"effort": "high", "score": null}]`。
- missing 只剩 12 檔無近期公開證據者，fill 輪次已送不出 provider 請求，無法用 missing 實測 max；先前 max 實測曾回 429（owner 2026-12-17），原因未明（額度/限流/max 不在免費範圍皆有可能）。
- AA Index：1214 max reasoning = 41（實測分）。

## 需求（owner 2026-12-17 指示）
- 將 `orca-v41-1214` level 直接改為 `{"effort": "max", "score": 41}`（reasoningParam 維持 reasoning_effort），sources 註明 AA max 41 與實測目的。
- 改完後 lower-score 替換 planned 應 > 0（取代 38 分以下報告），手動 fill 輪次（confirm、max_calls 小量先行）即可實測 max 是否真的可用：看 http 狀態、charged/費用欄位、回傳模型快照、是否寫入。
- 若 max 輪次回 429 或被拒：退回 `{"effort": "high", "score": 40}`（owner 假設值），取代 37 分以下，並在 sources 記錄 max 實測結果。
- 補/更新測試：registry 驗證、selection 選到 lower-score 目標、費用檢查不放寬（回報有收費仍拒絕）。

## 注意
- 不要改其他 route。本 PR 只是交接，實作另開 PR；Muse 不自行合併。實作上線後通知 owner，由 Muse 手動觸發小量取代輪次驗證。
