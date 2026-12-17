# 交接：orca-v41-1214 route score 設為 40

## 背景
- Route `orca-v41-1214`（模型 `deepseek/deepseek-v4.1-flash-1214-free`，OrcaRouter 免費）在 `config/conservative-pe-routes.json` 的 levels 為 `[{"effort": "high", "score": null}]`。
- score 為 null 時，fill 的 lower-score 替換層 planned 一直為 0，1214 只能補 missing，不能取代低分模型寫的報告。
- 2026-12-17 驗證：1214-free 手動輪次穩定寫入（單輪 max_calls=50 補 47 檔，missing 62→15；每檔約 5–8 秒）。OrcaRouter 官方公布額度 10 RPM / 500 RPD，無每小時上限。
- AA Index：DeepSeek V4.1 Flash 1214 在 max reasoning 為 41；本 route 用 high，AA 無 high 分數。

## 需求（repo owner 2026-12-17 指示）
- 將 `orca-v41-1214` 的 high level score 由 null 改為 **40**（owner 假設值，類似 modelscope route score 40 的處理方式），並在 sources 註明這是 owner 假設、非 AA 實測分數。
- 改完後 lower-score 替換應能啟動：取代分數低於 40 達替換門檻（現行規則至少差 3 分，即 37 分以下）的報告。
- 補/更新對應測試，確保 registry 驗證通過、selection 能選到 lower-score 目標。

## 注意
- 不要放寬費用檢查：沒附 inline cost 可接受（owner-confirmed-free），回報有收費仍須拒絕。
- 不要改其他 route 的 score。
- 本 PR 只是交接文件，實作請另開 PR；Muse 不自行合併。
