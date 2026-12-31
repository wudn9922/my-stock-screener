# 台灣指數每日官方成交金額

`^TWII`／`^TWOII` 的成交金額與成交股數是兩個量：`turnoverTwd` 單位元，`shares` 單位股。面額不可取代舊 Yahoo K 棒的 `volume`。兩份 `docs/report/index-turnover/{twse,tpex}.json` 只由 generated 的 `indexTurnover` 發布；不改封存、現有圖表或樣式。讀取入口為 `loadOfficialIndexTurnover('^TWII' | '^TWOII')`，呼叫端須保留 `source.notice` 與授權連結。

- [上市每日市場成交資訊：11672](https://data.gov.tw/dataset/11672)，月 CSV 為 FMTQIK 的 `open_data`。
- [上櫃日成交量值指數：17248](https://data.gov.tw/dataset/17248)，月 CSV 為 ST41 的 `o=data`。不用其他端點「仟股」或「仟元」欄。
- 兩資料集列明免費、採[政府資料開放授權條款第 1 版](https://data.gov.tw/license)；第 2 條允許公開傳輸與散布，第 3 條要求顯名。每份輸出保留提供者、資料集、條款、顯名說明及各觀測年度。這不是對交易所網站其他頁面、即時行情的授權判斷。

## 一次補歷史（本機、可中斷）

在含本功能的程式 checkout 及相容的專案 Python 環境下，先準備同 repo 的**唯讀**封存 checkout（不可把輸出指定到封存目錄）。預設 2021/01/01 起，到最新已收盤交易日。若已有本機封存就直接使用，不必重抓。

```sh
git fetch origin kline-archive
git worktree add --detach ../atlas-turnover-readonly FETCH_HEAD
# 在乾淨的程式 checkout 初始化一次，還原 generated 既有資料；中斷續跑不要重做 restore。
python scripts/generated_branch.py restore
python -m scripts.build_index_turnover --backfill --archive ../atlas-turnover-readonly
```

要分段可加 `--from-date 2021-01-01 --through 2021-12-31`。想單純離線檢查已產生的檔案，可在 Python 使用 `scripts.index_turnover_schema.validate(doc, 'twse')`；本機試抓而不打算發布時，`--output-dir /tmp/atlas-index-turnover` 可將結果完全留在 repo 外。已核對的列不可覆蓋；逐月原子寫入，Ctrl-C 後重下相同命令只抓仍有缺口的月份。兩個站合計串行，每次請求至少隔 6 秒；遇 403、429 或 Retry-After 不再查該站，本次不上替代來源。

確認結果後，獨立發布的本機命令是 `python scripts/generated_branch.py publish indexTurnover`，不要 git add、不要推 main。若和自然排程同時修改同一份，publisher 拒絕覆蓋；先把本機成果備份，另在乾淨 checkout restore 最新 generated，再重跑。歷史補檔不呼叫或啟動 workflow。

## 每日更新／失敗保護

沿用 data-status.yml 的台北 23:35 時段。只查最近七個已收盤交易日中的缺日；若啟用後遇到長時間中斷，每日每市場額外最多回查一個尚缺的月份；不把本機補歷史的起點誤當啟用日，也不重掃整個歷史。交易日取 XTAI 並扣除已查證的臨時休市。每列核對原始欄名、月內民國交易日、正整數元與股、官方兩位小數收盤與唯讀封存（檔案雜湊／日期／筆數通過後，按相同精度比較）。

來源失敗、缺日或收盤不符均保留既有列；`pending` 留原因，下次補，不填零或沿用前日。兩份資料分開監控，連續缺一個已到發布期限的交易日仍正常，缺兩個才落後。較舊、缺少任何既有列、修改歷史值或直接刪除的發布都拒收。圖表尚未接此讀取器；本 PR 不把 TWD 假裝是股數。
