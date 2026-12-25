# 美股日 K 封存落後稽核（2026/12/25 台北 12:00 截點）

[逐檔清單（551 筆，可依分類篩選）](symbols.csv)。這是封存與資料供應狀態，不是買賣建議；沒有增刪、轉寫、拼接任何股票行情。

## 母體與計數

讀取指定版本 [kline-archive](https://github.com/wudn9922/my-stock-screener/tree/c5f493f29076887412fcba64653721e079c6e795/index/us) 所有個股索引，使用專案的 XNYS 已收盤交易日曆。12/24 半日市**算一個交易日**，12/25 聖誕休市不算；條件是嚴格 **>3**（例如停在 12/18 為 4 日）。5,627 個美國索引中，排除 88 ETF、5 指數，留下 **5,534 檔 stock，551 檔落後**。封存保留已離開市場、變更代號以及後來確認不屬普通股範圍的歷史，不能將 551 解讀成 551 檔當前可交易股票漏抓。

之前「約 264」的可對照數是 [上一期全市場報告](https://github.com/wudn9922/my-stock-screener/blob/e9af309579bdf50d31c02f39af8c03a72cb12b32/docs/report/universe.json) 的 **265**（資料日 12/23）；它看當時現行名單 5,188 檔及近 21 個交易日的掃描訊號（實得 18 日），不是掃整個封存。265 中 263 檔當時在名單，另 2 檔僅因近期訊號納入；報告沒有列出名單與訊號聯集的總檔數。這 265 個代號均在 551 名單裡；另有 3 個未有索引的觀測未混成「已有索引但過舊」。把前一份 265 的相同代號逐一對回本次分類：248 檔原診斷來源修訂、15 檔原診斷歷史不完整、另外 AES 與 TECH 兩檔僅憑近期訊號納入（兩檔皆有除牌證據）。原列歷史不完整的 CNEY 同時有交易所停牌。**本 PR 修正的 10 檔全在原監控範圍之外**，正是舊名單入口漏掉它們。

其後自然完成的 [12/24 同口徑收集](https://github.com/wudn9922/my-stock-screener/actions/runs/51716361267/job/159872478803) 為 **273**（現行名單 5,188，271 檔名單內、2 檔僅近期訊號）；比 265 多 8 檔：LZMH、MTEN、NSTR、OMSW、PRFX、SAEN、VGAS、ZJK，均原已在本次 551 內。以下的擋檔原因取當次 [收集後狀態](https://github.com/wudn9922/my-stock-screener/actions/runs/51716361267/artifacts/17823509546)：例如 RUBI 由來源修訂轉為回抓歷史不完整。

本次查核期間，原排程之後自然寫入[新的封存版本](https://github.com/wudn9922/my-stock-screener/tree/6e4e39071f5b243e85049ffae02143b1adc73d42/index/us)。以相同 12/24 已收盤日重新掃過其全部 5,536 檔股票，仍是 551 檔落後；名單與各檔落後天數皆相同。未手動執行排程。

本次截點的兩份 NasdaqTrader 日目錄檔尾皆為 12/24 18:01 ET；551 中 **427** 有正式上市目錄紀錄，**124** 在兩表都沒有。只有證券行動公告／申報明確支持時才判定改代號、停止交易或下市。

| 主要分類（每檔只計一次） | 檔數 |
|---|---:|
| 已下市／原普通股已因完成收購或清算終止 | 49 |
| 改代號 | 38 |
| 交易所停止上市交易（含尚未證實正式下市生效者） | 38 |
| 歷史來源不完整，安全重抓無法通過 | 15 |
| 來源修訂等封存安全檢查未過 | 255 |
| 現行股票範圍排除（如特別股、封閉式基金、SPAC） | 146 |
| 已重現、此修正處理的程式漏抓 | 10 |
| 合計 | **551** |

- 每列是截至截點**可驗證的狀態**，不必然能解釋事件發生前每個缺口。上市停牌不等同公司不能在 OTC 交易；已公告未生效除牌不列「已下市」。例如 CNEY 最後一根 12/07，Nasdaq 12/18 才停牌，較早缺口另有歷史回抓阻擋紀錄。收購對價／重組後取得的新股票不自動等於同一檔的歷史接續。
- 15 檔「來源歷史不完整」不是聲稱當天沒任何報價；255 檔是舊資料不符安全附加條件，不是跳過下載。並存原因、完整官方證券名稱、來源回應及固定版封存索引請見 CSV。Yahoo 欄只保留查核結果，不存 K 棒。HTTP 200 仍須代號、USD、交易所時區與日線頻率吻合，且至少一列日期與 OHLCV 合格；即便吻合也不是公司沿革證明。只有舊代號無資料／404，不足以推論下市或批准改寫歷史；傳輸失敗亦不解讀為沒有行情。
- 收集證據：[官方 Nasdaq 上市表](https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt)、[其他美國交易所上市表](https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt)、[原排程逐檔診斷](https://github.com/wudn9922/my-stock-screener/actions/runs/51556446786/job/159340974759)、[同一執行的狀態快照](https://github.com/wudn9922/my-stock-screener/actions/runs/51556446786/artifacts/17756663864)。官方目錄與停牌頁是動態來源，所以逐檔保留當時的文字、狀態、名稱和交易所；沒把今天同名代號的新報價當成舊證券的證明。

另向原日 K 來源逐檔查詢：551 檔中，448 檔有 12/24 合格日線，56 檔只有較早的合格日線，10 檔無符合原標籤與類別的合格日線或回覆 404，另 37 檔傳輸／回應未能確認。這是行情可用性，不是下市、停牌或改代號證據。

### 重算「整個封存」的口徑（唯讀）

從程式 repo 根目錄執行，參數指向上列固定版本的封存 checkout；輸出應為 `5534 551`。日曆使用專案固定的 `exchange-calendars==4.13.2`。

```sh
python - /path/to/kline-archive <<'PYTHON'
import json, sys
from pathlib import Path
from datetime import date, datetime
from bisect import bisect_right
from scripts.us_archive_staleness import completed_sessions
rows = [json.loads(p.read_text()) for p in (Path(sys.argv[1]) / "index/us").glob("*.json")]
stocks = [r for r in rows if r["kind"] == "stock"]
sessions = completed_sessions(min(date.fromisoformat(r["lastDate"]) for r in stocks),
                              datetime.fromisoformat("2026-12-25T04:00:00+00:00"))
print(len(stocks), sum(len(sessions) - bisect_right(sessions, r["lastDate"]) > 3 for r in stocks))
PYTHON
```

## 已具體修正

| 名單誤排原因 | 這次落後的代號 | 守門條件 |
|---|---|---|
| 主上市市場 [TXSE 的 F 代碼](https://www.txse.com/regulations/id-codes) 缺漏 | CECO、CFR、IBOC | 只允許有明確股權描述的正式發行；未知交易所、測試證券、ETF、特別股及未分類債券 DDT 仍排除。與 NYSE Texas 的 M 不同。 |
| ADS 所代表普通股的交付權或純股權單位被誤認為獨立權利或商品單位 | AMX、RLX、KOF | 只辨識完整的股權句型；BSBR 的單位含優先股，不做推論。 |
| 發行人的營運型信託普通股被誤認為基金 | CODI、DHC | 只接受經發行人／SEC 核實的精確交易所證券全名，不接受同公司特別股。 |
| 營運合夥的股權存託憑證被當成非股權單位 | IEP、NEN | 必須明載有限合夥人權益；一般 corporate units 仍拒絕。 |

10 檔皆在交易所當日名單，且各自原有 Yahoo 日 K 來源回傳同代號、美元、美東時區且可驗證的 12/24 日線。以當日兩份目錄重放實際名單入口（不注入額外的 screener/SEC 回應），候選 **5,248 → 5,265，沒有任何舊候選消失**。另 7 檔新增候選 **DDS、ET、OBK、SUN、SUNC、TXCP、USAC** 由同一 TXSE F 修正帶回；都明載 Common Stock／Common Units，但沒有出現在這次落後名單，因此不是額外 7 檔修復。這兩個目錄重放計數**不是**實際日報在有附加篩選與行情驗證後的發佈母體。

名單重放與逐檔身份查核不會改變資料；查詢時刻記在 CSV，日線觀測限於 12/24 收盤。

本 PR 只修正名單入口。90% 全市場覆蓋門檻、禁止覆寫封存、原有來源驗證及重抓限制不變；10 檔往後可重新進入原管線，不代表已經補完歷史。

## 交由維護者決定；本次不刪不併

**已下市／原股已終止（49）**：ACA、ACVA、AES、ARI、ATKR、AYTU、BIPC、BNT、BOW、BWMN、BZH、CBZ、CHMI、DSGR、DV、DYNC、ELME、HLSQ、HZO、IBO、IDXG、INDV、IRDM、ITGR、KVUE、LRE、LXFR、LXP、MKTX、MLEC、NATH、NWE、OGN、PCRX、PERF、PSNL、PSQH、RAMP、ROKU、RPID、SCKT、SDST、SITC、SSTI、TECH、UTZ、VAL、WEAV、YHNA。

**改代號（38）**：ACHV→QUIT、ADIL→AZR、ATII→NANO、BKH→HZN、BOLD→AATD、CCHH→FDVS、CCXI→AGLT、CLGN→OPHI、EBMT→OBMT、EZRA→XGPU、FNGR→BFLR、FULC→SLTE、GNTA→SAEN、INM→MTRI、JBDI→ZYMX、KAZR→CRMN、KRAQ→NTAQ、LAB→TRLN、LRHC→SRTM、MGPI→CASK、MSGS→MSGK、MSGY→FFTT、NXTC→AVRX、OMEX→AOMC、OMH→OMSW、PAPL→PTIV、PASG→RMTX、PBK→POWB、PTLE→ZYN、RLYB→AVZO、RYET→FMND、SLE→SUPA、TGL→TSGB、UUU→DCM、VBNK→VRSA、VSME→FCDH、WPRT→AETR、XPON→ENGY。

逐檔說明另列 OTC 轉板、合併換股和有效日。包含反分割的改代號不能直接拼接原始 K 線；本稽核沒有自動對映或移除任何舊代號。
