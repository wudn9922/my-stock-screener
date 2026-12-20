# Atlas 公開日 K 草案 v1

僅在獨立暫存目錄建立 daily.json，未啟用排程或發布。從啟用日逐日累積。資料集僅提供最新交易日，無歷史回補授權假設或多年涵蓋承諾。原始成交價為新台幣，成交量為股數，未調整股利或分割。公司行動可能造成價格跳動。

## 顯名與授權

金融監督管理委員會證券期貨局，年份取自各筆交易日，版本為當日釋出 CSV。

- [盤後資訊 > 個股日成交資訊（臺灣證券交易所，11549）](https://data.gov.tw/dataset/11549) 選取 2330.TW、0050.TW。
- [上櫃股票收盤行情（證券櫃檯買賣中心，11371）](https://data.gov.tw/dataset/11371) 選取 6488.TWO。

此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。
[政府資料開放授權條款第 1 版](https://data.gov.tw/license)。使用端須保留機關、年份、名稱、版本、授權聲明及連結。Atlas 僅轉換日期、數字格式並篩選代號。未取得機關背書。

## 離線測試

使用專案 requirements.txt 環境執行 `python -B -m unittest discover -s tests -p test_public_daily.py -v`。合成資料只放暫存目錄，測試攔截下載。由既有 Research Python verification 執行。

## 未啟用的正式流程提案

1. 經獨立審查後，另開 PR 建立隔離的單一寫入者。台北平日 16:30 後執行，交易所曆與兩份當日資料一致才接受。正式啟用前核對兩個原始 CSV 的標頭、編碼、名稱及資料授權，停市或資料未齊時停止，可當日晚些重試。
2. 下載工作只給唯讀權限，使用獨立目錄。首次明確指定 `python scripts/public_daily.py STAGING_DIR --previous initialize`。後續從受信任的先前發布 commit 取得 daily.json 和預期 SHA-256，使用 `--previous EXPECTED_DIGEST`。勿信任任意目錄內自報的雜湊。禁止從舊封存或其他 API 補值。
3. v1 檔案含固定來源表、授權、口徑及連續 sessions。按 date、markets[資料集編號]、bars[含市場代號] 讀取。observedAt 為 UTC 抓取完成時間。csvSha256 核對原始位元組，rowSha256 核對解析後原始字串陣列的緊湊 UTF-8 JSON 加 LF。雜湊供追溯，來源信任仍取決於審查過的生產流程。重跑相同來源保持原檔，同日修訂、停牌、缺漏或斷日均停止整批。永久缺口需另審新區段，禁止自行重設舊資料。
4. 日後才建立獨立發布工作，只准將驗證通過的單檔以快轉提交到專用 public-daily-v1 分支，核對父版本，拒絕競爭寫入。保存受信任 commit 和檔案摘要供讀取端複核。不得更新 main、generated、kline-archive、既有網站或排程。

## 股市交易日的獨立核對

以兩所年度表的**股票交易系統**為準，平日扣除共同休市與僅結算交割日。開市、封關交易日仍是交易日。曆表用於驗證日期，不提供股價或歷史授權。原始表按西元年查詢並核對回傳年分。

- 2025 年 [證交所](https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?date=20250101&response=json) / [櫃買中心](https://www.tpex.org.tw/www/zh-tw/bulletin/tradingDate?date=2025&response=json)
- 2026 年 [證交所](https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?date=20260101&response=json) / [櫃買中心](https://www.tpex.org.tw/www/zh-tw/bulletin/tradingDate?date=2026&response=json)
- 2027 年 [證交所](https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?date=20270101&response=json) / [櫃買中心](https://www.tpex.org.tw/www/zh-tw/bulletin/tradingDate?date=2027&response=json)

只接受上述三年。2027 年 2 月 1 日封關，2 月 2、3 日僅交割，2 月 11 日開市。4 月 6 日、12 月 24 日及 12 月 31 日皆補假。超界時停止，須先核對兩所新年度表再另審更新。臨時停市或官方更正不自動推算，當日報價缺漏與後續斷日仍停止，待另審。交易資料及授權只採用 [11549](https://data.gov.tw/dataset/11549) 與 [11371](https://data.gov.tw/dataset/11371)。
