# 已下架的股市情緒頁測試

以下 `.ts.txt` 保留 Atlas 移除情緒入口前的原始 Playwright 測試；相對匯入也原樣保留。這些是歷史調查資料，不是目前網站的路由合約，不會被 Playwright 或 TypeScript 自動載入。

- 原本的頁面展示保存在 `src/pages/SentimentPage.tsx`，原本的週報解析驗證仍由 `tests/weekly-sentiment.test.ts` 執行。
- `tests/ui-sentiment.test.ts` 在 Node 單獨驗證封存保留的頁面呈現，不把情緒頁掛回 Atlas。
- `e2e-site/sentiment-retired.spec.ts` 驗證舊網址回到大盤、停止存取該研究的資料、一般市場功能正常。權證版面測試獨立保留於 `e2e-site/warrants-layout.spec.ts`。
