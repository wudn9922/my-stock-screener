# 再生輸出分支：保留政策、切換與回滾

本流程的預期切換起點是：PR #154 已合併，尚未 seed、未設定 `GENERATED_BRANCH_MODE`、未切換 Pages；執行前必須由 owner 確認這些前置狀態。這份後續修改落實 owner 的保留政策：K 線與財報留 main，截圖只留最新版本，勝率每 20 個日曆天留快照。開關關閉時仍將產物提交 main；兩種模式都禁止清除 K 線 CSV、都會產生勝率快照。本次不刪除現有資料、不改寫 main、不執行正式切換、不建立遠端 generated、不合併 PR。`trim-history.yml` 已刪除。`main` 的 Git 歷史是稽核紀錄，任何模式都不修剪、不 force-push，ref `95184ade` 必須保留。`generated-squash.yml` 只處理 `generated` 分支。

## 盤點與容量

盤點基準為 main `109d05566213cd3ba76e9d9ab78b69aae370c159`（2026-10-22）。[完整逐檔清單](generated-path-inventory.tsv) 涵蓋 `docs/`、`data/` 全部 **9,636 個受追蹤檔案**，每列含路徑、`regenerated`／`record`、bytes 與理由；目錄按其中各檔案分類，不將混合用途目錄整批移走。[機器可讀基準](generated-baseline.json) 記錄 SHA、數量、大小及近 7／30 日估算。

| 路徑 | 分類 | 理由 |
| --- | --- | --- |
| `data/*.csv` | record | owner-retained K-line history；2,515 個 CSV 永久留 main 與完整歷史，不因過期、下市或退出掃描名單刪除 |
| `docs/index.html`、`docs/wsj.png`、`docs/barrons.png` | regenerated | 再生報告／截圖；先保留目前版本，即使目前 main.py 主要寫 JSON |
| `docs/atlas/**` | regenerated | `atlas/` 原始碼的 build:pages 與行情資料產物 |
| `docs/report/{latest,universe,breadth,breakouts,growth,rates,rates-history,themes,themes-tw,tw-chips}.json` | regenerated | 定期重建的報告 |
| `docs/report/series/**`、`docs/report/research/**` | regenerated | 指數時間序列、驗證後發布的公開市場資料 |
| `docs/report/breakouts-archive/<asOf>.json` | regenerated 分支內永久保存 | 每 20 日一次的不可修改快照；未來新增檔案由 universe owner 發布，daily squash 保留全部快照 |
| `docs/report/fundamentals/{tw,tw-finmind,us-sec}.json` | regenerated | 官方來源自動下載的基本面快取 |
| `docs/report/financials/**`（包括 `index.json`） | record | 所有財報與完整 git 歷史明確保留 main |
| `docs/report/fundamentals/` 其餘檔案 | record | 財報續跑狀態、回補進度、凍結名單、來源紀錄；包括未來的 `q4-8k-state.json` |
| `docs/handoff/**`、`docs/report/q4-8k/**`、`docs/report/sec-q4-eps-*/**` | record | 人工審核、答案集、研究證據 |
| q4-eps 分類／acceptance ledger、fiscal-period 報告、coverage／restoration／ohlcv-backfill 報告、驗證與 review 文件 | record | 診斷、決策與驗收紀錄；即使可用腳本產生，也保留歷史 |
| 其他／未明確列入搬移白名單的檔案 | record | 不確定就留 main；新增搬移範圍必須另外 review |

共 **86 個 regenerated（118,368,959 bytes）**、**9,550 個 record（217,582,375 bytes）**。其中 K 線 CSV 為 **2,515 個、44,139,973 bytes**；每列理由已改為 `owner-retained K-line history`。相較 PR #154 的原始盤點，此次也更新至最新 main 的路徑與大小（多一個財報檔）。這些是 current tree 大小，不是歷史大小；當前尚無勝率快照，未預先建立任何正式快照。

組裝網站保持目前 `docs/` 的全部 **7,121 個 URL 路徑**，總計 **291,811,361 bytes，278.29 MiB**，為十進位 1 GB Pages 上限的 29.18%。`data/` 始終留 main，且不在網站 artifact 中；generated 的 workflow relay 也不會上傳網站。未來勝率快照會在同一 `/report/breakouts-archive/` 目錄提供。每次組裝重新測量，達到 1,000,000,000 bytes 就拒絕部署，並在 Actions summary 輸出大小。

**main 預期仍會每天成長。** 近 30 日保留路徑的新版本物件本機大小約 **91.09 MB，3.04 MB／日**：K 線 **34.23 MB，1.14 MB／日**、財報 **45.57 MB，1.52 MB／日**，其餘永久紀錄約 **0.38 MB／日**，另加程式碼與人工提交。近期 7 日含大量回補／修補，約 **7.59 MB／日**（K 線 3.28、財報 3.62 MB／日），不可當成穩態。開關尚未啟用時，再生輸出仍照原流程累積 main，勝率快照也暫存在 main；切換後 main 不再累積再生輸出的版本，但會持續保留 K 線與財報的歷史。

**generated 每日 squash 後約為目前 118.37 MB（112.89 MiB）的單一 current tree，加上全部不可修改的勝率快照。** 以目前 `breakouts.json` 的 13,406 bytes 估算，每 20 個日曆天新增一份約 **13.4 KB**，長期平均約 **0.67 KB／日、0.245 MB／年**；實際取決於未來報表大小與資料日期。其餘產物只留當前檔案，大小會隨資料改變，沒有每日歷史版本的永久累積。截圖不另建 archive。相鄰兩次 squash 之間仍會有當天產生的短期 commits，GitHub 清除不可達物件的時間另計，因此 repository storage 不會立刻等於 current tree 大小。

估算方法：`git log --raw --no-abbrev --since='30 days ago' origin/main -- docs data keepalive.txt` 的 new-side blob 去重，再以 `git cat-file --batch-check='%(objectname) %(objectsize) %(objectsize:disk)'` 計算本機物件大小；pack／delta、既有 blob 重用、回補與人工提交會影響數字。這些不是 GitHub 壓縮後增量的保證。既有 main 的歷史不會因這次修改變小，也不會做任何 main 歷史壓縮。

## 20 日勝率快照

2026-11-14 起，全市場進場成功率在台北時間週六排程／workflow_run 更新（若任一市場 asOf 滿 7 個日曆天或檔案無效，其他執行也會補跑；workflow_dispatch 可選 auto／force／skip）。全市場清單、寬度及風險警示每次照跑。跳過計算時不呼叫 builder，不修改 breakouts.json、breakouts-history.json、breakouts-archive/*.json；generated 的 owner delta 只發布有變更的路徑，append_only 仍拒絕刪除或覆寫快照。

`build_full_market_breakouts.py` 成功建立 `breakouts.json` 後，以報告層級 `asOf` 判斷快照日期；這個欄位是各市場 `asOf` 的**最新日期**，各市場自己的日期保留不變。判斷不使用 `generatedAt`、執行日期、交易日數或 run 次數。市場頁繼續讀取原本的 `breakouts.json`，不改 panel URL 或統計內容。

- 沒有快照：建立 `docs/report/breakouts-archive/<asOf>.json`。
- 最新快照距報告 `asOf` 少於 20 個日曆天：不建立。
- 相隔至少 20 個日曆天：建立一份與當次即時報告 **byte-identical** 的快照。
- 同日重跑：即時報告可更新，既有快照的內容與 mtime 不變。較舊的報告不回填或覆寫快照。

新檔用同目錄暫存檔加 exclusive hard link 發布，避免半份 JSON 或覆寫既有檔案；只清理暫存檔。manifest 的 `append_only` 白名單讓 publisher 拒絕修改／刪除快照，restore 也不會覆蓋不同內容或移除缺於 generated 的本機快照。daily squash 複製完整 tree，所以所有歷史快照的檔案仍在。開關關閉時 `universe-full.yml` 也會將同一目錄提交 main，切換後則由 `owners.universe` 發布至 generated。

## 寫入與部署設計

唯一開關是 repository variable `GENERATED_BRANCH_MODE=1`。執行範圍由 [`.github/generated-paths.json`](../.github/generated-paths.json) 定義。

- 每個 reader job 以 main 的程式執行，先從 generated 還原所需的全部再生輸入到原路徑；刪除已在 generated 消失的舊輸出，避免 main 舊副本混入。K 線、財報與紀錄仍從 main 讀取；restore 不搬移、不清除 `data/*.csv`。
- 每個 writer 只發布自己白名單內、相對還原基準真正改變的檔案。使用獨立 git index，fetch 最新 tip，將自己的變更重新套在新 parent，再 normal push；失敗最多重試五次。這是 index 層的 rebase，不會 reset／stash／commit 工作目錄中的其他檔案。
- 不同 producer 的變更可同時保留；同一個檔案被另一個 run 改成不同內容時，拒絕覆蓋並要求重跑 producer。daily／universe 的 `universe.json`、daily／rates 的 rates 等重疊輸出也適用。
- daily job 透過 `records.daily` 先 normal push `data/*.csv` 到 main，保留每次版本；主程式的 `prune_stale_csv()` 永遠不刪檔，publisher 也拒絕發布 CSV 刪除；原子寫入的暫存檔改用 `.tmp` 並忽略 `data/.tmp-*`，錯誤清理不會刪除 K 線 CSV。Actions 的 `.cache/universe-full/bars/` 是另外的暫存快取，不等於永久的根目錄 `data/*.csv`。
- `financials.yml`、`fundamentals.yml` 先 normal push 財報／永久狀態到 main，再將 growth 等衍生輸出 push 到 generated。`refresh-us-rates.yml` 的測試 fixture 仍在 main。Atlas `.nojekyll` 若有變化仍在 main。
- `main.py` 的內嵌 publisher 在新模式停止自行 push，統一由 schedule 最後發布。`dify_report.py` 先只發布 screenshots，讓 LINE 即時取圖，再由 schedule 完成其他 daily 輸出。新送出的 LINE 圖片使用 `raw.githubusercontent.com/.../generated/docs/*.png`，避免拿到 main 的凍結副本；網站 `/wsj.png`、`/barrons.png` 路徑維持相同。歷史訊息中的 raw/main 圖片 URL 是 Git 分支內容 URL，不是 Pages URL，PR 2 移除 main 副本後不能靠 Pages 路由保留這種 URL；為遵守既有 URL 相容性，PR 2 必須把 main 的兩個凍結 PNG 留下作相容副本（不再更新，仍不會日增）；generated 持有之後的最新圖片。
- `q4-8k-backfill.yml` 只還原讀取輸入；fill 仍寫入 `backfill/q4-8k` 供審核，diagnose／backtest 仍寫 `runs/q4-8k`。財報、`q4-8k-state.json`、答案集不會送到 generated。既有 `95184ade77cd30c565d3873e9f9050f3ec7c0054` pin 不變。
- `keepalive.yml` 僅每月提交 root `keepalive.txt` 到 main，沒有搬移範圍，保留原行為。
- 每日 UTC **22:11**（台北隔日 **06:11**）執行 squash，避開晚間研究流程與 UTC 19:37 fundamentals 的 90 分鐘預算；使用最新 generated tree 建立無 parent commit，驗證 tree SHA 相等，且只執行 `--force-with-lease=refs/heads/generated:<已讀取 SHA>`。遇到併發更新重新讀取再做；程式沒有 force main 的路徑。
- Pages workflow 以 main 靜態文件加上 generated 的 docs 白名單組裝 `_site/`，用 `actions/upload-pages-artifact@v3`、`actions/deploy-pages@v4` 部署。main 與 generated 的 push、所有現有 main writer 的 `workflow_run`、squash 完成、手動觸發都支援；失敗流程也可能已儲存有效的部分輸出，因此完成時仍檢查最新 tree。
- 組裝時另由已發布的 `tw-chips.json`、`tw-monthly-revenue.json` 產生單股頁用的小檔（`report/tw-chips/<代號第 3、4 碼>.json`、`report/tw-monthly-revenue/<同>.json`，各約 100 個），只存在 `_site/`，不提交任何分支；小檔不存在或無效時，前端改讀完整檔案。
- `generated-pages.yml` 保留對 main／generated 的 push 設定；`GITHUB_TOKEN` 的 push 不會觸發另一個 push workflow，發布仍靠 main 上各 producer 的 `workflow_run`。新 seed 不再建立 `.github/workflows/generated-pages-relay.yml`；過渡期間只接受內容完全相符的舊 relay。合併後由維護者從 generated 移除舊檔，純 orphan 分支的外部直接 push 不應依賴該分支觸發 Pages，必要時在 main 手動觸發。restore／assemble／squash 仍會拒絕混入的程式碼、K 線、財報及人工紀錄；20 日勝率快照依既有規則保留。
- Pages 每次讀最新 main／generated tip。較舊的 run 看到較新的 run 已開始就正常結束、不部署；較新的等進行中的部署完成（`scripts/pages_settle.py`）。不再取消 run，避免產生取消通知；`assembled-pages` concurrency 只用來避免兩個部署重疊。

## Reader 查核

| Reader／用途 | 輸入與處理 |
| --- | --- |
| `main.py`、`report_metrics.py`、daily breadth／themes／rates | schedule checkout main 後先 restore latest／universe／series；`data/*.csv` 直接來自 main，路徑不變 |
| Atlas directory／valuation／fundamentals_us／events／refresh-watchlists | atlas workflow 先 restore；原本從 `docs/atlas` seed `atlas/public` 的 fallback 邏輯不變；build base 保持 `/my-stock-screener/atlas/` |
| 財報／growth／官方基本面 builders | financials／fundamentals workflow 先 restore universe、latest、themes 與再生快取；K 線與 financials 始終直接來自 main |
| universe／breakouts／chips／themes-tw／rates | 各 workflow 在 builder 前 restore；`.cache/universe-full` 的 Actions cache 保持原樣 |
| research institutional／volume／alerts／SEC／world | 每個 collector 與 publisher 都 restore；artifact 模組 allowlist、checksum 驗證及 collectors 無 write credentials 的分隔保留 |
| `scripts/research_{coverage,storage_audit,store}.py`、本機 screener／OHLCV／swing 工具、Atlas preview／驗收工具 | 本機先執行下列 restore 命令；CLI 的預設檔案路徑不變。這些工具不會假設 main 永遠帶著 current cache |
| `atlas-review.yml`（含 full-market-report job）、`research-review.yml` | 所有 PR reader jobs 也在測試／預覽前 restore，PR 2 刪除副本後仍能讀到 inputs |
| Atlas `src/report/*`、`StaticSeriesProvider`、財報讀取端 | 原本同源 `../report/`、`report/series`、`financials/` 與 research 子 JSON URL 全部由相同 docs layout 提供；以全站逐檔 SHA-256 比較覆蓋 |
| LINE report link／LIFF app | `REPORT_LIFF_URL`、Atlas Pages base 均不改；網站根報告、Atlas、report JSON、圖片的 Pages URL 不變；raw 圖片傳輸例外如上 |
| Supabase `market-chart`、`user-settings`／Cloud Run `breakout_alert`、Discord query | 搜尋程式及兩個 Dockerfile，沒有從 checkout 的 docs/data 讀取或從 raw/main 取這些輸出的依賴；Docker 明確只 COPY breakout_alert，`.dockerignore` 排除 docs/data。Supabase 的 Pages CORS origin 保持相同；資料仍走外部行情 API／Supabase |
| git history readers：`build_q4_eps_answer_set.py`、`backfill_financials_us_market.py`、`report_financials_us_coverage.py`、`restore_yahoo_nulls_from_git.py` | 全部 financials 路徑、index 與歷史不動，trim 禁用，答案集 pin 不動；需要完整歷史的本機使用完整 clone，不把 generated 當歷史來源 |

本機／臨時工作環境在切換後先執行：

```bash
git fetch origin main
GENERATED_BRANCH_MODE=1 python scripts/generated_branch.py restore
# 現在使用原有 CLI；writer 若需要發布，用對應 owner：
GENERATED_BRANCH_MODE=1 python scripts/generated_branch.py publish daily
```

切換後不要手動將整個 `docs/report` 再生輸出提交 main。`data/*.csv` 是 main 的永久紀錄，正常更新必須提交；PR 2 不能 git-rm 或 ignore `data/*.csv`、financials、任何人工紀錄。

## Owner 切換順序

PR #155 的實際 CI 曾讀到 `GENERATED_BRANCH_MODE=1`，且既有 generated 含舊政策的 K 線 CSV，因此新白名單在 restore／live overlay 階段拒絕該 tree。這與上述預期起點不同；此時不能直接 seed 或切換，也不能為了通過 CI 忽略 K 線保護。須先由 owner 核對 main 已完整保留全部 K 線，另行確認既有分支的政策遷移或回復前置狀態，再執行以下流程。本 PR 不修改這些正式設定或正式分支。

1. PR #154 已合併；先 Review 並由 owner 合併這份保留政策後續 PR，再開始切換。本次工作只開 PR，不代為合併。先暫停排程／外部 dispatch，**等待所有 in-flight writer 與 chained workflow_run 完成**；確認沒有舊模式 run 還能寫 main。這一步避免 seed 與設定變數之間遺漏最後一次輸出。暫停的 workflow 名單：schedule、atlas、financials、fundamentals、universe-full、research-data、tw-chips、themes-tw、refresh-us-rates、q4-8k-backfill、keepalive；記錄原本哪些已停用，之後不要誤啟用。
2. **先 seed**：在 owner 的完整 clone 執行 `python scripts/generated_branch.py verify --ref origin/main`，再執行 `python scripts/generated_branch.py seed --push`。後者會重新 fetch main、驗證每個搬移 blob、建立 orphan generated；若遠端已有 generated 則拒絕覆寫，必須先查明原因。使用 owner 可寫 workflow 的既有 git 憑證（PAT 需 workflow scope，或 fine-grained token 的 Workflows write）；因為初次建立固定的 relay workflow，不能使用一般 workflow 的 GITHUB_TOKEN 來 seed。這是憑證權限，沒有新增模式開關。此時 variable 仍未設定。
3. **設定 repository variable `GENERATED_BRANCH_MODE=1`**。檢查 generated 的 current files 與 seed 命令成功；不要將同名 secret／其他開關當成替代。
4. **Settings → Pages → Build and deployment → Source：GitHub Actions**。既有 custom domain／路徑不變。若 `github-pages` environment 有 deployment branch 限制，允許 main 與 generated relay 的部署 ref。手動觸發 `Deploy assembled Pages`，確認成功與 summary 容量；再恢復原本啟用的 producers／外部排程。generated 只是儲存分支，**不要**把 branch Pages 改成從 generated/docs 發布，否則會缺少 main 的財報及紀錄。
5. **觀察至少完整一天**：daily、Atlas、financials→fundamentals、universe、research 兩個市場時段、themes-tw、chips、rates 都須有成功 run；手動-only workflow 可檢查設定／按需執行。確認每次 producer 結束後都有 Pages run、頁面時間正確、LINE／LIFF 圖表與 research 子檔可載入，main diff 只有 K 線／財報等白名單 records／fixture／keepalive／code，generated 沒有 financials 或手工紀錄。若有同檔衝突，重跑該 producer；不要 force push。
6. **然後才開第二個小 PR**：僅對 manifest 選出的 regenerate 檔案 `git rm` main 副本，加適當 ignore 防止本機誤提交；保留 main 的全部歷史、`data/*.csv`、financials、fundamentals 永久狀態與人工紀錄。為保留舊 raw/main PNG 連結，保留兩個凍結 PNG 副本並在 PR 2 說明這個相容例外。先檢查 seed 成功證據、generated 有所有 current outputs；生成器合法刪除的過期 hashed Atlas bundle 應以 seed manifest 和 producer run 追溯；CSV 永遠不屬於可刪除範圍，不能把意外缺檔當作清理。PR 2 diff 必須只有已核准搬移路徑與 ignore 規則，沒有新 generator 行為。此 PR 也不要自行合併。

PR 2 搬移路徑可用 manifest 與保守 predicate 選出（輸出 NUL 分隔給 `git rm --pathspec-from-file=... --pathspec-file-nul`）；不要用 `git rm -r docs/report`。用 full clone 驗證 `git cat-file -e 95184ade77cd30c565d3873e9f9050f3ec7c0054^{commit}`，並確認 `git merge-base --is-ancestor <切換前main SHA> origin/main`。

## 回滾

**快速回復 PR 1 的原行為**：暫停並 drain producers，**取消設定 `GENERATED_BRANCH_MODE`**，再將 **Settings → Pages → Source 切回 Deploy from a branch，main /docs**，恢復 producers。PR 1 還保留 main 的舊副本，故立即可回到切換前版本；最新 generated 副本仍在 generated，沒有被刪除。這兩個設定恢復的是程式／部署路徑，不會自動把新資料寫回 main。

**要保留切換後最新內容，或 PR 2 已移除 main 副本**：在暫停／drain producers 後，先建立可 review 的回滾分支：

```bash
git fetch origin main
python scripts/generated_branch.py rollback-branch --branch rollback/generated-20261022
git push origin rollback/generated-20261022
# 開 PR 到 main，確認只還原 generated 的最新檔案／合法刪除，不改 records。
# Owner review／合併這個回滾 PR 後，再取消 GENERATED_BRANCH_MODE，切回 main /docs。
```

`rollback-branch` 只建立本機新分支，不 push、不改 main，不帶入 generated relay，並用正常 parent 保留全部 main 歷史。PR 2 後不能只切 branch Pages source 就期待缺少的 HTML／Atlas 自動回來。回滾時不刪 generated，方便核對與再次切換。

`trim-history.yml` 已刪除。`main` 的 Git 歷史是稽核紀錄，任何模式都不修剪、不 force-push，ref `95184ade` 必須保留。`generated-squash.yml` 只處理 `generated` 分支。回滾也不得重建 `main`。

## 驗證

- `python -m unittest discover -s tests -p test_generated_branch.py -v`：20 個整合／契約測試通過（隔離 bare origin，沒有 production 寫入），涵蓋 K 線的兩種模式提交／禁止刪除、archive append-only／每日 squash 保留、orphan seed、重複 seed 防護、全部盤點分類、開關、main.py 內嵌 push 防護、owner scope、財報分流、刪除／新增檔、模擬 PR 2、不同 producer push race、同檔衝突、每日 squash 與 lease race、producer 在 squash 後繼續、回滾分支、禁止 record 混入。
- `python scripts/generated_branch.py verify --ref origin/main`：用同一個 main SHA 做本機 orphan seed、分離 main 靜態檔案與 generated overlay，再逐檔比較 URL 路徑與 SHA-256；7,121 檔、291,811,361 bytes 完全相同。全程不 push。
- `python -m unittest discover -s tests -p test_kline_retention.py -v`：2 個測試通過：過期、下市與損壞 CSV 在兩種模式都不刪除，原子寫入失敗也保留舊 CSV。
- `python -m unittest discover -s tests -p test_full_market_breakouts.py -v`：12 個通過，涵蓋完整市場 builder 與首次／19 日／20 日／同日重跑／最新快照／asOf 的規則。
- `python -m py_compile main.py dify_report.py scripts/generated_branch.py tests/test_generated_branch.py`、`actionlint 1.7.7 -shellcheck=''`、`git diff --check` 通過。actionlint 未另跑 shellcheck。
- PR 的 `Generated storage verification` job 會重跑 git 測試、從**當下 main**做 byte-identical 驗證，並用 upload-pages-artifact 打包供下載；切換後改驗證 live overlay，避免 PR 2 已刪 main cache 時把缺檔誤當基準。`Atlas PR verification` 照原有測試／browser 流程執行，新增 restore 支援。
- 實際 production Actions deploy、Pages source 切換及一整天觀察屬 owner 合併後 rollout，這次不執行；即時 CI 結果以 PR checks 為準。
