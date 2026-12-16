# 交接：擴充 Ember 補值選檔邏輯

## 背景
- 保守本益比補值每小時改用 HY4（routes=orca-hy4，每輪最多 10 檔），Qwen 報告預計很快清完。
- Ember（OpenRouter meta/muse-ember-1.1:free，AA index 41）每天 50 次免費額度，台北 08:00 重置；已排 2026-12-17、12-18 08:10 各跑一輪（conservative-pe-ember-fill.yml，confirm=true、replace_qwen=true、max_calls=50）。
- 目前 Ember script 只會：先補 missing，再依最舊優先替換 Qwen 寫的報告。Qwen 清完後，Ember 額度會大部分浪費。

## 需求（repo owner 2026-12-16 指示）
Ember 選檔順序擴充為：
1. missing（無報告）
2. Qwen 寫的報告，最舊優先
3. AA index ≤32 的模型寫的報告，最舊優先（與 Ember 41 差至少 9 分；HY4 為 35，不在此列）
4. 其餘報告，最舊優先（太久沒替換的）

在免費額度（max_calls）內依序替換，直到額度用完或無可替換。

## 注意事項
- 需要報告 metadata 能辨識寫作模型與其 AA index、以及報告時間；若現有資料缺 AA 對照，請建立模型→AA index 對照表並註明來源日期（AA 分數會變，勿硬編死無註記）。
- 維持現有安全邊界：zero-price routing、no paid fallback、no Gemini、confirm 閘門、actor=owner。
- log 建議新增各類別 replaced 數，方便回報（missing / qwen / low-aa / stale）。
- 不要更動每小時 HY4 補值（conservative-pe-free-fill.yml）的行為。

## 驗收
- Qwen 為 0 時，Ember 仍能依序替換 AA≤32 與最舊報告，用滿 max_calls。
- 既有 missing/Qwen 行為不回歸。
- 趕在 2026-12-17 08:10（台北）Ember 排程前上線 main。

## 交接方式
本 PR 僅為交接文件，由其他 AI 實作；Muse 不自行合併。
