# 交接：orca-v41-1214 先實測 max，可用登記 score 41，不可用退回 high 40

## 背景
- Route `orca-v41-1214`（模型 `deepseek/deepseek-v4.1-flash-1214-free`，OrcaRouter 免費）在 `config/conservative-pe-routes.json` 的 levels 目前只有 `[{"effort": "high", "score": null}]`。
- score 為 null 時 lower-score 替換 planned 一直為 0，1214 只能補 missing，不能取代低分報告。2026-12-17 手動輪次已把 missing 清到只剩 12 檔無近期公開證據者。
- AA Index：DeepSeek V4.1 Flash 1214 在 max reasoning 為 **41**（實測分）；high 無 AA 分數。
- max 能否用在這條免費 alias 上**尚未實測**：OrcaRouter 官方 reasoning 文件寫 minimal/max 在部分模型可用，DeepSeek V4.1 Flash 本身支援 low/high/max；Orca 公開 free-package 目錄確認免費額度 10 RPM / 500 RPD，未寫 effort 上限。repo 設定只登記 high 不等於 Orca 拒絕 max。

## 需求（repo owner 2026-12-17 指示，取代先前 high score 40 版本）
1. 先實測 1 次 `deepseek/deepseek-v4.1-flash-1214-free` 帶 `reasoning_effort: "max"`（或 Orca 支援的等效寫法，如 -max 後綴）：確認 http-200、charged=false（或無收費欄位且用量 $0）、回傳模型為 1214 快照。
2. 若 max 可用：levels 登記 max 為第一 level、score **41**（AA 實測分，註明來源），high 可保留為 fallback（score null 或 owner 假設 40，擇一並註明）。lower-score 替換應能取代 38 分以下（差至少 3 分）模型的報告。
3. 若 max 不可用（被拒、被降級、或有收費）：退回 high level score **40**（owner 假設值，註明非 AA 實測），取代 37 分以下報告。
4. 補/更新對應測試：registry 驗證通過、selection 能選到 lower-score 目標、費用檢查不放寬（回報有收費仍拒絕）。

## 注意
- 不要改其他 route 的 score。
- 本 PR 只是交接文件，實作請另開 PR；Muse 不自行合併。
