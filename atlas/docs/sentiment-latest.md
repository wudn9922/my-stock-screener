# 每週股市情緒：最新報告格式

> **已封存（2026/12/22）**：股市情緒週報專案已結束。以下保留原資料格式與當時的發布說明供查考，不要再執行或重啟原訂週日 22:00（台北）的外部發布工作，也不要新增或覆寫台、美任何情緒層（含分析師觀點）的報告；Atlas 不再列出入口或讀取此檔。既有報告、樣本、標註與歷史檔案不需搬移或刪除。

排程接通後，只覆寫 main 的 `docs/sentiment/sentiment-latest.json` 這一檔。不要新增歷週檔案或寫入 `docs/atlas`、`docs/report`、`generated`。程式 PR 不提交實際週報；試跑範例留在 `src/report/fixtures/sentiment.sample.json`。在 `atlas/` 裝好相依套件後，用 Node.js 22 驗證待發布檔：

```sh
node --experimental-strip-types scripts/validate-sentiment.mjs ../docs/sentiment/sentiment-latest.json
# 也可傳入其他待發布暫存檔。未傳路徑時只驗證內建試跑範例。
```

驗證器與頁面使用同一份 schema（`src/report/sentiment.ts`）。交接的試跑資料只是第一份範例，不能當作歷史週報或對照基準。

## Schema v1

- `schema_version: 1`、`kind: "report"`、`sample_date: null`；`generated_at` 寫實際產出時間，ISO 8601 必須附 `+08:00`。`period` 為 `{ "start": "YYYY-MM-DD", "end": "YYYY-MM-DD" }`；不知採樣期間時填 `null`。報告不使用檔案到達或頁面重整的時間冒充產出時間。僅範例可用 `kind: "sample"` 與獨立的 `sample_date`。
- `markets` 固定含 `tw`、`us`；各含 `retail`、`youtube`、`analysts`。有觀測的層級填 `bullish_pct`、`bearish_pct`、`neutral_pct`、整數 `sample_size` 與 `wow_change_pp`。三個百分比在 0–100，總和容許 0.2 個百分點的四捨五入誤差。無有效樣本的層級填 `null`，不是 0% 或中立；非逐則判讀、群組定義不同等口徑以 `basis_note` 明示。
- `wow_change_pp` 是同口徑相較上一期的百分點差 `{"bullish": +2, "bearish": -3, "neutral": +1}`（實際 JSON 正數不加 `+`）；沒有同口徑上一期就填 `null`。頁面不保存過去報告，也不自行補算週變化。
- `highlights` 可為空陣列。每筆有 `market`（`tw`／`us`）、`stance`（`bullish`／`bearish`／`neutral`）、`summary`、`source_name`、實際 `date` 與不含使用者名稱或密碼的 HTTPS `url`。沒有可核對來源不補寫。摘要、註解和引用文字皆是純文字，不是 HTML。
- `excluded` 可用與 `markets` 相同的市場／層級鍵填剔除總數（離題、機率型、無方向等）；未知用 `null`，只有確認沒有剔除才寫 0。不知道整份統計時可省略。選填的 `summary` 可為 `null`。`notes` 陣列記錄方法、分母與限制。

## 發布與重整

現有 `Deploy assembled Pages` 接收一般可觸發 Actions 的 main 推送，不限路徑；組裝時直接複製未被 generated 接管的 `docs/**`，包含這份獨立資料檔。它不在 `Atlas Research Terminal` 的 `atlas/**` 建置觸發範圍，更新週報不用重建前端。資料要等 Pages 部署完成才會出現在公開網站。GitHub Actions 內建 `GITHUB_TOKEN` 產生的推送不會單獨觸發另一個 push 工作流程；排程須用原本已獲授權、可觸發現有部署的發布方式，不需新增服務或改排程。本次實作不連接或測試外部排程。

資料 URL 固定為 Atlas 子目錄旁的 `sentiment/sentiment-latest.json`（主站為 `/my-stock-screener/sentiment/sentiment-latest.json`）。重開頁面或按重試重新讀同一 URL；瀏覽器使用 `cache: "no-store"`，並不走 Atlas Service Worker Cache Storage。真正的 HTTP 404 才顯示有明確樣本標籤的 12/14 試跑資料；連線或格式錯誤另行顯示，不能用試跑資料掩蓋。部署完可直接核對公開 JSON 的 `generated_at`。

讀者文案：用「與上一期的樣本不同，不能直接比較」，不輸出資料欄位、null 或製作自評（如「未灌水」）；發佈前執行上述驗證。數值欄位仍照規格保留 null。
