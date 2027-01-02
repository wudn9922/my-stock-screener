## 外資買進可改選「8 週穩定買進」
新選項（網址 `fb:8`）找近 8 週外資持股增加至少 1.5 點、走勢 R² 至少 0.9 的股票；排行檔多 `line` 欄位，原本兩個 13 週選項與已存清單不變。
請核對舊檔沒有 `line` 時不列任何股票。尚未獨立審查。

## 外資買進可改選「3 點以上」
「外資 13 週持續買進」多一個 3 個百分點的選項（網址 `fb:13:3`），其他規則不變；原本的 1.5 點仍是 `fb:13`，已存清單不受影響。
請核對兩個選項只能擇一。尚未獨立審查。

## 選股新增市值下限
台股、美股都可選公司市值下限（網址 `cap:N`，原始幣別），和其他條件同時成立才列出；沒有市值的股票會被排除。
請核對沒有市值欄位的報告群組會標示「暫不套用」，而不是清空名單。尚未獨立審查。

## 台股外資買進條件改用「買進純度」
「外資 13 週持續買進」不再看直線 R²：13 週增加至少 1.5 點、賣回不超過買進的四分之一、近 4 週仍占增加量 15% 以上；越買越快的股票也能選到。
請核對舊檔沒有 `buying` 欄位時會停用條件，不會顯示未篩選的名單。尚未獨立審查。

## 美股年度與單季申報版本
只更正同列其餘可核欄位均支持的一格。不同版次保留原值與申報證據，季度歸屬另核。尚未獨立審查。

## 選股新增台股「外資 13 週穩定買進」
外資持股比率 13 週增加至少 1.5 個百分點且近乎直線往上，日均成交額 2,000 萬元以上；每日籌碼排程每次最多回補 10 個舊交易日，讓後加入的股票也有 13 週紀錄。
請核對沒有紀錄的股票不列入、來源失敗時不顯示未篩選的名單。尚未獨立審查。

## 市場新增「排行」與內部人買進條件
台股外資持股增減（部署時由 tw-chips.json 計算；增資、換股的單日跳動改用三大法人買賣超）與美股內部人買進排行；選股「籌碼」可篩董事或主管買進，舊的 `ib:1` 不變。
請核對增減點數的起算日、基金與大股東不算董事主管，以及資料缺漏時不顯示未篩選的名單。尚未獨立審查。

## 保守本益比：新增近 5 年 EPS 逐年成長的適用條件
與原 10 年條件擇一即可，台美股相同；卡片標明符合的條件。實測選股由 414 增至 537 檔，仍低於 600 上限。尚未獨立審查。

美股金融業利息費用僅補 10-Q 直接列報且兩項核算一致的空格。請核對 secFillSources 的費用明細、淨利息與申報期間。獨立審查待完成。

美股已收盤缺口與歷史調整公平交錯；請核對不新增候選、限時與冷卻不變。尚未獨立審查。

美股歷史補值僅寫入 SEC 直接申報且同口徑的空格。請核對 EPD 每單位淨利、利息費用與 secFillSources。獨立審查待完成。

## 美股 EPS 缺口
正常刷新後限量核對 SEC 直接申報的同口徑資料；無法證實的 EPS 留白，圖上區分缺值與實際零值。

## 美股內部人：補上三種傳輸中斷的有限重試
僅針對 TLS 意外結束、HTTP 狀態碼中途截斷和網路重設多試一次；連續失敗保留原報告，限速與總預算不變。

## 美股指數日 K 表頭採用較新的報價觀測
封存讀取時間不再冒充報價時間；表頭保留各來源自己的漲跌基準，與選取的歷史 K 棒互不影響。

## 美股圖表：盤前結束後不再將舊盤前價當作表頭行情
依紐約交易時段到點收起盤前價格，保留歷史明細及已確認的盤後隔夜顯示；不改一般交易報價與自選。

## 美股日內圖：區分報價時間與最後一根分 K
15、30、60 分沿紐約開盤格點辨別報價樣本；保留無法證實的原始列並標明未確認；不改動同時間量比與累計量比對。

## 美股內部人申報：暫時性傳輸錯誤限次重試
僅遇到可辨識的短暫錯誤才重試一次，共用原本的限速與預算；拒絕存取、限流或持續失敗均不發布部分報告。

## 私人持倉歷史與每週回顧
保留雲端庫存變更，以對帳單與成交前後股數辨別平倉、部分減碼和待核對的交易；仍持有部位可選擇納入。

## 交付與讀取失敗復原
日報監控只認 main，Pages 補上狀態、權證及市場寬度校準；行事曆失敗按需重試，新聞摘要暫時失敗仍可查閱已公開截圖。

## 美股新聞：區分未發布摘要與已公開截圖
文字摘要不存在時從公開的新聞圖片索引顯示來源和快照日期；不讀取私人訊息，不改發布授權。

## 世界指數快照：較新封存優先
封存末筆日 K 的交易日與封存日期一致且晚於日報時，收盤與 1 日漲跌分別採用可用的日 K 數值與日期，缺值的欄位保留日報。

## 世界匯率圖表與指數快照標示資料日
匯率及商品表頭直接顯示日線日期與沿用狀態；世界指數清楚區分收盤、單日漲跌與歷史報酬的來源，不更動報價或請求。

## 歷史本益比副圖保留連續週收盤的折線
資料中斷多次也不再全圖退回散點；缺週保留斷線，只有孤立的有效觀測顯示單點。

## 保守本益比：對證據引用不符限次重試
同一供應商最多重答一次，原證據與驗證條件不變；額度不足或仍不合法照常報錯。

## 大型權證清單只比較當頁報價
符合超過 200 檔時按代號固定分頁，只查並排序當頁價差；標明比較範圍、覆蓋數及來源取得時間。

## 自選分時走勢與行情明細
盤中走勢使用同一交易時段成交，無分時證據時標記歷史走勢；新增可捲動行情明細與手機欄位隔離。

## 站內提醒與 iPhone 背景推播
以帳號與事件保存未讀，僅在對應訂閱確認前景已顯示後略過手機推播。

## 修復 iPhone 多則通知的圖表跳轉
保留同時顯示的近期通知，辨認先前一則被點開的股票；無法判定時不猜測代號。

## K 線圖價格軸與歷史瀏覽操作
回到最新鍵移至工具列；右軸只顯示數字，區分最新收盤、啟用均線及已查證時段的盤後成交。

## 圖表：跳到日期後直接回到 K 線
成功定位會關閉對話框；日期超出範圍則保留輸入，手機日期欄與按鈕置中。

## 財報頁：區分河流圖估值口徑與財報檔日期
河流圖直接標明 EPS 口徑、期末與採年度的原因；健康總覽分開顯示檔案時間與財報期間。

## 台股主要指數報價時間與美股選股名單口徑
指數報價標出資料本身的日期與時間；美股全市場區分原始名單、資料列、指標異常和篩選前可用檔數。

## 修正股票搜尋的快速送出與 ETF 代號
搜尋尚未完成時，Enter 尊重選中的 IPO、指數或股票，未驗證的單一裸代號則等候；全站與權證也支援台灣 ETF。

## 同業財務比較可顯示有效樣本中位數
依本股期末對齊各同業的歷史財報，以各自幣別計算年增；標示載入及排除原因，少於三家不估計。

## Atlas CI 各工作使用同一組資料版本
固定來源 SHA，世界行情沿用可驗證的 PR 基底；快照或必要測試失敗不能略過。

## 個股 K 線可跳到已載入日期
不改週期、不補抓；休市標示實際定位日，超出目前區間則提示。

## 相對大盤可自訂同市場股票或 ETF
共用日線快取，只比對可驗證同幣別交易日；大盤 RS 排名不變。

## 美債 ETF 費用率來源與查核日期
只顯示已核對的費用，區分 TMF 總與淨費用率，其他靜態欄位不沿用查核。

## SEC 財報初始化：按職責拆分
整理資料抓取、解析與合併模組，保留原本的命令入口和財報輸出。


## 美股公司簡介：批次辨識及審核輸入
依 SEC 發行人識別碼去重，只有來源吻合且通過審核的簡介可進入輸出，不改正式網頁。
## 歷史看盤保持時間定位
價格標籤固定在最新 K 棒；查看歷史時更新不推走畫面，可保留縮放返回最新。

## 資料狀態保留三十天歷史
保存公開來源與工作流程的狀態變動，歷史檔損毀不影響當次快照。

## 成長篩選拒絕無效草稿
季度、年度與附加條件輸入有誤時暫停預覽和套用；修正或移除該條件後恢復。

## 確認為 ETF 時說明歷史本益比不適用
依臺灣交易所官方商品目錄辨識 ETF；不請求該基金的個股財報，不改普通股缺值與重試行為。

## 圖表來源不再把未知成交時間顯示為矛盾資訊
保留頁首的報價時間與來源的最後 K 棒時間；來源本身無交易時間時僅顯示休市狀態。

## 圖表可用鍵盤逐根讀取 K 線
從「指標」展開讀值，不佔用圖表高度；可用方向鍵、Home 與 End 查閱交易時間、開高低收及成交量，不攔截圖表外的按鍵。

## 台股五分 K 圖例完整顯示漲跌幅
依報價實際寬度排列；空間不足時換行，保留指標列與原有報價格式。

## 回測輸入即時說明
初始資金、費率與均線參數不合法時顯示中文原因並停用執行；不更動有效輸入的運算。

## 當季財報與成長卡標明 EPS 分母
同一財報期依既有資料顯示元／ADR 或元／普通股；不換算數值，不以股票代號推測口徑。

## Python 維護：清理 Bugbear 警告
保留既有配對行為與輸出；以相同的離線資料和最新版 main 核對。

## 延長盤漲跌只比對正確場次的收盤
盤前採前一個交易日，盤後採同日；缺可驗證收盤時保留價格與時間，不顯示漲跌。

## 美股內部人集體買進：SEC Form 4
收錄近 90 天買進並標記近 30 天至少三組內部人的股票；新增個股卡與美股篩選，來源失敗保留前次資料。

## 資料狀態顯示個股摘要實際發布結果
區分更新、未變、沿用舊版和拒寫；舊摘要損壞可重建，拒寫時保留已發布的摘要與狀態檔，資料狀態仍獨立發布。

## 財報頁按需載入公司簡介目錄
移入已驗證來源、驗證 SEC 發行人與檔案大小，讀不到只顯示產業。

## 修正圖表空白處的十字線讀值
滑到沒有 K 棒的時段不再沿用最近一根的價量與均線；移出圖表恢復最新讀值。

## 上櫃外資圖：連線恢復不漏接
從請求開始接收 online 事件；失敗只補抓一次，成功不額外下載。

## 原物料和匯率圖卡開啟完整圖表時保留週期
只傳遞同一商品圖卡的日／週／月選擇，不改清單入口、換商品或回測。



## 週線與月線回測清楚標示涵蓋週期
末根日期是週期標籤，不冒充最後成交日；不改回測窗口或績效。



## 突破成功率：依訊號當日的市場寬度分組
依站上 60 日均線的比例比較強、中、弱市，保留原勝率與報酬口徑；寬度缺值不猜測，小樣本不顯示數字。



## 我的資料狀態可重整與分享
桌面子頁寫入原有路由；市場路由規則回到 app 層。


## 台股缺口：明示零成交才暫停補抓
只接受完整官方同日報表明示零成交，30 天後重新確認；補到 K 線即清除紀錄，不造假 K 線。

## 財報頁：台股月營收與籌碼區載入版面
個股只在載入與有資料時保留版面；未收錄、錯誤使用精簡說明，ETF 和指數不載入兩張卡片。

## 封存暫停：分辨到期未入列原因，記錄首筆價量差異
只增加有界診斷；不改重試、驗證、寫入或清理規則。

## 選股結果可切換技術與基本面欄位
只顯示已讀取的欄位，不變更網址、排序、篩選或 CSV。

## 連續看圖可共用 1／3／6 個月視窗
切換只改圖表可視範圍，沿用原始日線請求與指標暖機。

## 日報與全市場的股票欄位共用解碼契約
保留真零、缺值及來源特有欄位；補欄位錯序與來源等價測試。

## 建立價格提醒前檢查價格
價格必須大於零且有限；無效時提供中文提示，不新增提醒，也不影響舊設定載入。

## 除息事件密集標記的點擊驗證
縮放後依實際點中的事件核對每筆日期、金額及提示，避免重新排版時等待已拆開的群組。
## RVOL 放量與縮量門檻驗證
保留實際輸入並說明範圍錯誤；門檻無效時只顯示 RVOL 數值、不判定異常。

## 世界指數比較列可用新分頁開圖
每列使用原生圖表連結，保留普通點擊的清單排序與鍵盤導覽。

## 財報價量驗收等候上方版面完成
先確認財報與台股籌碼完成載入，再實際點擊價量分析；保留真實區段資料與比率檢查。
## 台股分割：跨年見證及停牌平線
排除休市日後再選分割見證；額外年度失敗不影響要求區間完整性。分析換算舊尺度佔位平線，圖表保留 throughDate 後原始價。
## 台股籌碼：完整覆蓋才認定排程已送達
上市或上櫃單邊延遲時可照常發布可用資料，但不擋掉下一次備援補抓。

## 台股大盤圖表使用指數點
加權與櫃買的報價單位改為指數點；個股仍顯示 TWD，行情與交易時段不變。
## 外資副圖保留選取的交易日
僅由讀者操作更新日期；淨買賣與總持股共用選取，重繪不跳日，沒有持股快照時不補值。
## 修正重開圖表時的副圖排序
外資與本益比同時還原時，依已建立的副圖排序，不等候畫面繪製，也不更動手機主圖高度。
## 圖表歷史本益比副圖
每檔記憶日／週本益比副圖，與外資副圖固定排序，維持手機主圖空間。
## 上櫃外資及陸資實際總持股趨勢
櫃買中心每日股數快照與買賣超同圖、不同刻度；只畫已發布日期，缺值不補。
## 圖表：分開區段極值與當根影線穿插
已完成區段取實際高低價，兩類可獨立切換；縮放時錯開標記並保留同根明細。
## 手機圖表：收合櫃買外資明細
外資摘要移至工具列下方，副圖另留高度；展開可查日期、股數與資料狀態，不擠壓價格圖。
## 財務頁顯示產業與公司概況
沿用全市場分類；已核對的公司簡介附官方來源，缺資料不以 AI 猜測。

## 圖表：逐根均線影線穿插與縮放
依顯示門檻篩選幅度，縮圖淡化標記；不改突破策略與通知。

## 外資日線副圖與持股日期
指標可逐股顯示／隱藏；櫃買已公開的買賣量與持股比率分列，上市維持官方連結。

## 圖表密集除息標記
股利與分割事件依縮放簡寫、縮小或分組；點選可讀各筆原始日期與數值，不改行情資料。

## 近期事件標示櫃買處置歷史驗證截止日
最新公告距今超過 1 天（例如週末後）不再沿用該歷史，近期事件維持上一版；本次不變更發布規則。

## 美股封存調整：顯示冷卻、重抓與續接證明
建置摘要追蹤開跑時已阻擋的美股；歸檔計畫另按原因統計略過數量，不更動佇列、冷卻或價格驗證。

## 台股現金股利：由資料快照宣告顯示期間
顯示用起訖日直接沿用產出邊界；尚未附日期的舊快照不推算期間。

## 近期事件：短暫保留櫃買處置公告歷史
現行官方資料與近期已驗證歷史有重疊時保留，仍揭露缺口；無證據或逾期不發布。

## 維護工作流程表格
將依賴稽核放回同一張表，文件排版以外不變。

## 海外指數日 K 修復依交易所日期比對
只有同一交易日且來源時區相符，才用最新行情補缺收盤價或修正落後的高低價；正常 K 棒與昨收基準不變。

## 啟動畫面不再預告自選清單
從控制台或其他直達連結進站時，載入前只介紹 Atlas；原有進度、錯誤提示與重試按鈕不變。

## 世界指數分開標示報價與日 K 的交易日
較新的指數報價不代表已取得該日日 K；缺有效 OHLC 時保留原圖並標示日期。

## FOMC 公告時刻與來源
僅按聯準會已公布的時刻換算台北日期，保留美東時間及可點選來源；日期限定的事件不推測時間。
## 美股分時量比保留原量並檢查同場累計
已完成 5 分 K 股數超過 Yahoo 同場累計時，不呈現該日同期量比；不改價格或量柱。

## 休市權證停止無效的大量掃描
僅在可靠休市樣本沒有可比價差時暫停大清單；保留依代號瀏覽與開盤恢復。
## 選股條件輸入無效時不顯示舊筆數
套用按鈕提示修正，條件列標明上一次有效輸入；修正後恢復即時預覽。
## 美債殖利率的觀測日與快照時間
分列 FRED 10 年期的觀測日期與 Atlas 台北快照時間，附 H.15 發布時程；不更動資料來源與排程。

## 資料狀態：說明選股名單排除檔數
區分近五個交易日無日 K、歷史不完整而未列入者，以及已列入但資料日較早的股票；既有數字與發布門檻不變。

## 美股來源小幅修正只續接新 K 線
共同四位小數精度比對，保留既有封存並留下可驗證的續接收據。

## 富果即時行情：只授權本人的 Atlas 副帳號
管理員可授權或撤銷一個副帳號，沿用同一金鑰與額度，不授予其他權限；預設關閉。

## 切換商品時隔離上一張圖的行情來源
下一個商品的 K 線尚未抵達時只顯示載入狀態，不沿用上一檔的來源、時間與提示。

## 世界指數日漲跌使用交易所交易日
澳洲夏令時的開盤日棒不再被當成昨收；同日報價不會和自身比較。

## 美股永久 K 線停更稽核
依已收盤的交易日列出停更代號、最後日期及已知原因；只讀，不改寫封存。

## 圖表預設 EMA20、個股均線一鍵重設
預設僅供觀看；重設保留清單和畫線、移除原均線並停止群組／自選均線提醒。

## 台股分 K 富果即時試點（僅管理員）
保留一個跳動單位的價格驗證；量差只記錄，不因量差退回。

## 台股現金股利：辨識期間內無除息
標示快照涵蓋的起訖日期與完整歷史另存；沒有資料的持股不會被當成期間內零事件。

## 手動刷新區分新 K 棒、末根修訂與來源未前進
提示標示實際 K 棒時間；來源回傳空或較舊資料時保留原圖，歷史資料說明仍可在原處查看。

## 個股研究：依策略與單筆風險模擬初次進場
計入雙邊成本，保留買力與跳空情境提示；試算不更動任何持股或停損。

## 財報 EPS 圖表標示公告來源與期末
只在實際使用 8-K 稀釋 EPS 時標示其來源；股數調整後只在原始公告值旁標示，營收與其他欄位不變。

## MEXC 行情與一般圖表共用看盤版面
交易對頁沿用圖表視窗、繪圖面板和全螢幕操作，維持現貨／合約資料與畫線隔離。
## MEXC 持股圖表：區分 BlackBerry 和同名加密貨幣
依交易所正式商品代號補齊七個股票合約，並在持股入口驗證 BB 股票、BounceBit 和指數 ETF 的去向。

## 歐洲 50 指數時區核對
依 Yahoo 實際回應改用 Zurich，保留其他指數與跨日場次檢查。

## 同時間量比不跳過缺資料的前一交易日
日曆可驗證時不代用更早日，日曆不可用時明示比較基準未驗證。

## 美股五分鐘圖分開顯示可證實的秒級報價尾筆
只有與來源報價完全相符的零量平尾筆才與 K 棒分開，其他非格點尾筆保留並標示。

## 陸股僅保留世界指數
前端與行情服務共用完整代號白名單；舊清單與畫線保留，個股連結明示不支援。
## 外部排程抵達監控與工作流程穩定性
外部投遞早到歸屬、收據告警、Groq 免費額度節流、Action 鎖版與短工作收尾時限。

## 修正 SEC 財報表日期與股數單位解析
用官方 EX-99.1 的真實欄位重播，保留原日期、股數與每股盈餘交叉核對；未執行正式回補。

## 台股封存可重新核實 Yahoo 缺少的官方交易日
只用具名交易所資料與原始四日收據驗明新舊基準；無法證明就維持阻擋。

## 美股提前收盤回測按交易日曆判定 K 棒完成
用日曆修正早收盤與假日週的完成時間，仍以資料實際取得時間為上限。

## 國際指數缺量說明不再引用台灣 MIS
保留量能未驗證原因；僅加權與櫃買指數補充 MIS 口徑限制。

## 海外指數圖表保留報價來源與時段
世界指數以點數顯示；只以當日來源時段判斷開收盤，不把美股交易時間、美元或日 K 日期當成海外行情證據。

## 台股分 K 成交量核對
台股五分 K 加總與同場累計不符時保留每根原量，只標示唯一可能的量柱；該交易日不計同期量比，舊分頁與快取仍獨立。

## 台股分 K：分開區間、成交與資料取得時間
排除非區間報價樣本，明示台北時間與尚未涵蓋的尾盤；延遲來源收盤後僅再確認一次。

## 日債分開顯示資料日、快照產生時間與公布時程
標註財務省下個日本營業日上午公布與 Atlas 日報更新，未改資料來源或排程。

## 美債與日債以基點顯示月變動
只換標示單位，保留殖利率、利差及月差計算，避免誤認為投資報酬率。

## 法人買賣超顯示統一使用張／股
摘要、柱狀圖與明細沿用相同整張／零股格式，保留原始股數查閱；不變更報表或衍生計算。

## 突破達成率警示區分低分位與提醒期
標明快照資料日；分位仍偏低不等於提醒仍有效，統計與舊快照判讀不變。

## 分時 K 線回到前景後即時補行情
圖表離開畫面就停輪詢，回到過期的分時圖只補抓一次；背景標籤和其他分頁各有回歸測試。

## 股價頁首只標示本筆報價的更新時間
分 K 更新或繪圖暫緩套用不會替未變動的頁首報價製造新時間。

## 通用 8-K 單季稀釋 EPS 回補
財報工作流程可依核對過的申報補一筆缺值，保留公告期末、評級與來源；例行排程不啟用。

## 題材輪動市場分頁可用鍵盤切換
與大盤分頁一致：方向鍵、Home、End 同步焦點、顯示與網址。

## 台股指數即時報價與日 K 分開標示
圖例標明選取 K 棒的交易日；新交易日只有報價時不製造 K 棒，同日已確認的 K 棒也不因缺列而消失。

## 權證到期日篩選保留原生輸入
報價時鐘不再覆寫日期編輯，日期提交或移出焦點即更新篩選，換頁與清除條件均有回歸保護。

## 權證報價來源中斷時暫停分批查詢
MIS 佇列繁忙仍讀取有效快取；連兩批無來源時暫停，區分無掛單與來源中斷，保留進度可繼續查詢。

## 訊號事後表現依所選期間列出待查證訊號
以相同訊號日界線統計近 1、3、6 月；舊快照明示六個月合計，不作為短期數字。

## 世界指數最新值標明來源日期
最新欄並列行情本身的交易日；長區間封存、日報日期與頁面更新時間不再混用。

## 籌碼檔異常情境各用獨立頁面
保留缺檔、無法解析、財報正常與無頁面錯誤的檢查，不在 WebKit 導覽中取消前一情境的背景行情請求。

## 週末補齊 BTC/USDT 日 K
週日與週一原生排程只驗證與發布已完成的 BTC/USDT UTC 日 K，不重抓股市資料或更新其他商品。

## 五個 K 線封存工作流程共用 Python 安裝步驟
按比對、抓取與發布所需分組載入；保留原本的 Python 版本、套件範圍與檢出順序。

## 個股研究檢視可分享與還原
研究網址可還原比較設定；同股切分頁不重設圖表，一次返回原頁，換股或指數不殘留上一檔的比較。

## 突破家數背離顯示歷史累積進度
目前家數有值但歷史分位未成熟時，顯示不含當日的有效樣本數與門檻；舊快照仍標示資料不足。

## 外匯日 K 來源代號不符時留下可核對的證據
只記錄已知的預期及回傳代號；無法確認的日線仍不採用，保留上次有效快照。

## 財報來源按實際期別顯示
當季財報標示所選季度的期末日與來源；歷史來源在切換供應商或缺期時分段，保留欄位回補說明。

## 持股與觀察清單事件摘要
預設關閉；僅已送達才記收據，區分傳送前錯誤與結果不明，限制並公平分配每日重試。

## 訊號績效：區分已知待查證與原因不明的缺漏
依現行調整阻擋與逐日更正證據分組；新增 10% 保護、保留未知缺漏門檻，並說明未計入的訊號。

## 選股結果區分本益比載入中與缺值
可見列尚未完成估值時顯示省略號；確認無資料後顯示缺值原因，不改篩選。

## BTC/USDT 明示已收盤但尚未發布的 UTC 日 K
依全天候交易日曆提示快照落後幾根日 K；保留真正的價格與資料日，不把當日尚未收盤的 K 線算入。

## 全球商品圖表保留來源的新鮮度
沿用的報價不再標為最新，分開呈現實際取得時間與 K 棒資料日。

## 部署時保留舊分頁需要的靜態檔案
只保留有限容量的舊版帶雜湊資源；不保留舊頁面、服務工作器或行情資料。

## 道氏狀態機搬遷試行
僅搬移 dow_states；保留舊入口與同一模組實例，並測試匯入、命令列及既有狀態轉換。

## 價量分頁分別標示分時與日 K 的資料日
同時間量比標明本次與對照交易日，RVOL20 數值旁直接顯示日 K 日期；不更動計算或取數。
## 標明一般盤最後成交的台北時間
美股一般盤與盤後並列時，桌面及手機均明示收盤時區，保留原始成交時間與報價判定。

## 使用公開封存驗證訪客圖表與舊資料隔離
訪客測試離線載入公開日 K，保留不讀裸鍵、不顯示匯入等原有斷言。

## 整理 Python 測試的匯入路徑
由 pytest 設定統一管理，保留既有 unittest 檢查、測試資料生成器和正式腳本入口。

## Research 安裝與依賴稽核共用清單
按工作範圍安裝，僅研究套件清單與版本界線會觸發研究重跑。

## 讓 Atlas 瀏覽器測試清冊可核對
明列全跑、專項與待驗收，保留既有全部案例並增補 13 個案例。

## 台股封存修復按實際交易日核對
依雙錨複利區間修復；優先保留普通股查證額度，收據核對先前五筆有量交易與右錨點盤後時間，錯誤尺度可隔離。

## 避免長開 Atlas 時日線二次快取不更新
同代號的有效日線在報價期限內共享原始來源資訊；離線舊值、登出與手動重整不沿用舊請求。

## 日報以候選股最新 K 線覆蓋率守門
台美股分別按市場指數資料日檢查可評估檔數，不再把行情造成的入選數縮減誤判為資料缺失。

## 顯示設定支援鍵盤操作
開啟時焦點進入設定視窗，Tab 不跑到背景，Esc、關閉按鈕或點背景都會將焦點送回設定按鈕。

## 未登入的分時圖不再顯示「載入行情」
顯示登入提示時隱藏圖例的載入字樣與延遲標籤；改看日 K 後照常顯示。

## 存成清單前提示搜尋關鍵字不會儲存
有填關鍵字時說明條件清單和 LINE 熱門會儲存什麼；手動自選、篩選規則與儲存格式不變。

## 圖表與全球頁只保留一個主要內容地標
圖表工作區沿用原本版面，由 Atlas 外框統一提供螢幕閱讀器的主要內容地標。

## 大盤市場分頁支援鍵盤切換
左右方向鍵可循環切換市場，Home／End 跳至首尾，焦點、網址和顯示內容同步。

## 世界指數圖例區分隱藏與缺資料
未顯示的指數標為「已隱藏」並可重新顯示，保留缺資料提示與原有載入、比較邏輯。

## 資料健康總覽按市場計算成長指標檔數
台美股只計各自股票，不再拿跨市場檔案的總數當作單一市場涵蓋數。

## 自選行情標示每檔日線日期
日線基準和盤前盤後報價分開顯示；舊日線不再看起來像同日成交。

## 穩定封存圖表與舊資料提示的端對端測試
以可視區與輪詢時機對齊快轉，並明確登記舊頁面測試的封存離線回應。

## 拆開財報歷史涵蓋與最新季缺值
資料不足逐欄說明；重試只作用於發起重試的股票。

## 限制根目錄 Python 套件的主版本
依兩組 CI 實際安裝的版本，為七個套件保留同主版更新、排除下一主版。

## Atlas 導覽、延遲載入與圖表狀態拆分
沿用原有路由、分頁標籤、畫面載入時機和訂閱順序，將設定與圖表初始化從主元件分離。

## 收斂公開資料 HTTP 下載工具
三個唯讀 GET 沿用既有逾時、標頭、解碼與快取，加入大小上限，不增加請求次數。

## 單一不支援的排程不影響其他列
排程無法推算時保留執行紀錄，標明無法判定，不偽造預期間隔。

## 隔離 Actions 回應中斷
兩次執行紀錄查詢分別處理 HTTP 傳輸中斷，不洩露回應內容或影響其他工作。

## 排程成功時間以快照為準
略過快照之後才完成的執行；保留當時可見的最近成功紀錄。

## 統一建議均線及融資溫度的 Python 版本
兩個工作流程改用既有的 Python 3.12，排程、依賴宣告及執行步驟保持不變。

## 統一 ATR 與 20 日區間寬度的篩選定義
網址、標籤、可用性與實際篩選共用同一份規則；不改原條件。

## 收斂 Python JSON 檔案讀寫
保留各產生器的編碼、格式與錯誤處理，只在完整寫入後原子取代舊檔。

## 權證到期日旁顯示剩餘天數
採台北日曆日計算並顯示「剩 N 天」或「今日到期」，不改掛牌判定、篩選、排序或報價。

## 權證頁分清訪客限制與來源缺報價
訪客按代號排序並說明需登入；登入後才區分報價抓取和缺報價。

## 區分選股的年度與近四季本益比
年度虧損不覆蓋近四季本益比的說明；選股和匯出數值不變。

## 區分主題輪動與產業熱力圖
明確標示不同資料範圍，統一使用成分股報酬中位數，不變更計算。

## 台股現金股利補抓：不再每天重抓
缺現金欄位的股票等 30 天例行更新再抓；空回應不覆蓋已知股利；單列錯誤不丟掉整檔現金資料；補抓名額先扣掉例行請求。

## 延長盤報價四項後續
仍在關注名單的股票每 3 天更新會員收據，離開名單後不會隔天就被刪；單列錯誤不再讓整份名單失效；接近時限的請求視為略過而非來源失敗；資料狀態頁的小時數改讀發布值。

## 台股缺口修補四項後續
還原快照的 20 日均量排除無成交日；指數不列修補目標；名冊不明時回報 unknown；修補補丁包含新建檔案。

## 明列共用產物的寫入者與衝突規則
CI 攔截未明列的跨發布者路徑重疊；不改既有發布、合併或拒寫規則。

## 台股本益比：來源失敗仍要告警
證交所 OpenAPI 失敗而沿用舊資料時照樣標記失敗；單一筆較新的舊紀錄不會卡住更新；停牌等非當日列保留自己的日期；沿用的紀錄不重複加工。

## 台股暫時性比例修補五項後續
歸檔日誌不再套用主日誌保留期；年底區段會讀隔年資料；未解決的相鄰候選視為衝突；失敗的官方查詢只扣一次額度；解除隔離規則兩處一致。

## 權證：已下市條款不再保留到到期日
兩個市場主檔都沒有的權證（觸及界限、提前收回、已過最後交易日）直接移除；保留檔案只留仍掛牌的條款；舊檔欄位格式錯誤時正常擋下，不會崩潰。

## 台股分割校正三項補強
分割證明更新時改用最新一筆而非永久失效；確認步驟失敗不再讓全市場建置跳過；前端讀不到分割目錄時 5 分鐘後重試。

## Pages 部署合併短時間內的多次觸發
多個資料工作接連完成時先等 90 秒，只部署最後一次，避免撞到 GitHub Pages 部署頻率限制。

## 延遲的每日排程被略過時不再觸發下游重建
每日報告被時段防重複略過、沒有發布時，全市場、題材、財報與 Atlas 不再跟著重跑同一交易日。

## 60 季財報表格量測前先等完整出現
只等第 61 個表頭附加完成再計數，不改產品程式；推測連線抵銷已由 #529 處理。

## 外部排程同時段只發布一次
16 個排程可明確加入；手動維護不去重，不作為成功發布證據。外部投遞的週六全市場更新照常計算進場成功率。

## 單元測試逾時放寬到 20 秒
共用 CI 機器偶爾卡住數秒，預設 5 秒逾時會讓正常的測試誤判失敗。

## 台股封存無成交平線歷史基準
比較前 80 個交易日；覆蓋不足不告警，保留目前觀察值、日期與基準。

## 測試代理容忍瀏覽器重置連線
被拒的預先連線若遭瀏覽器重置，不再拋出未捕捉的 ECONNRESET；仍照常記錄並報錯。

## 資料狀態顯示排程與最後成功時間
覆蓋 16 個排程；依相鄰時段判斷延遲與缺失，API 失敗不假裝沒跑。


## 永豐同步跳過零股數並保留錯誤分類
不改同步帳戶或 SQL；用合成資料覆蓋零筆、融券及去識別化錯誤。

## 台股現金股利補齊
缺 cashEvents 提前到期；正常更新優先，新增請求受原配額、間隔與時間限制。

## 台股日線分割與面額變更
只採用公告及實際交易日證實的換算；不改寫封存、不猜未確認分割。

## 台股封存缺日與無成交處理
保留封存原始列並標記零量平盤，排除統計；補抓先預檢、確認來源方可套用。

## 瀏覽器預先連線不再誤判測試失敗
測試假資料實際回應過的 HTTPS 網域，可抵銷同次數被拒的預先連線；未 mock 的請求照樣報錯，Chromium 驗證。

## 盤前盤後報價輪替與過期清理
延用 Nasdaq 的成交時間與原預算；批次共用連線，僅經可靠清單證實後清舊檔。

## 產出資料依擁有者設定保留規則
權證只刪除已到期或已確認移轉的檔案；保留訊號及財報歷史。

## iPhone 網站推播啟動路由
先訂閱路由事件再核對當前網址，避免推播已開新網址但畫面還停在自選清單。

## 台股封存壞片段確認與修復
同口徑官方重抓才修；仍壞時可逆隔離，來源失敗不移除日線。

## 上市本益比保留實際公告日期
只接受日期與覆蓋皆合格的證交所日報；未公告沿用上一期，不改櫃買。

## 每日選股排程重複觸發
以時段和成功發布證據判定略過，保留人工 force；驗證跨午夜、佇列及發布失敗。

## 對帳單已套用但狀態未更新
只重算同帳戶可證明的訊息狀態；有手動冪等 SQL，未套正式資料。

## 資料狀態顯示台股封存健康
監控分割候選、壞片段、缺檔及無成交比例，未知不當成零。

## 美股選股隔離指標異常
先用現有配額查證拆股，無證據的衍生指標留空、排除排序並記數。

## 研究頁僅讀單檔股票的位元組範圍
資料站忽略 Range 時取消回應並顯示錯誤；保留既有索引與 206，Vitest 及 Chromium／iPhone WebKit 驗證。

## 美股分割事件與日線調整依據
共用 Yahoo 分割資料；僅在分割比例與日線斷層一致時還原，不推測成交量。

## Atlas 瀏覽器測試禁止正式網路請求
所有 Playwright 入口預設阻擋未 mock 的外部流量，報告只含主機、路徑；Chromium / iPhone WebKit 驗證。

## 美股財報幣別變更
兩次相隔至少一天且新幣別歷史完整才整檔重建；保留舊幣別修訂、ADR 基準及安全拒寫，未呼叫正式來源。

## Atlas PR 瀏覽器回歸分片
完整站台回歸分六台獨立建置，保留單 worker、截圖與原名 verify 必要檢查；不改測試條件。

## 權證清單重試即時載入狀態
自我審查：以標的與 attempt 隔離結果，合併同一失敗畫面的重複重試；新增 503 延遲、有效零、再試及切標的取消測試，保留顛倒日期不查報價，無獨立審查。

## 世界指數歷史報酬
自我審查：海外指數讀取既有公開封存，保留每日報告報價並標明封存日期；不改個股／大盤工作區資料或假日規則，無獨立審查。

## 未來 14 天事件更新失敗保留快照
自我審查：分離載入狀態與最後有效公開事件快照，取消過期請求，保留訪客／持股投影規則；新增 503、重試、切頁與零事件測試，無獨立審查。

## 指數圖表均線與 index_configs 共用（大盤）
自我審查：指數 1D/1W/1M 的 SMA 即 index_configs（僅管理員自動儲存，其他人唯讀並擋編輯）；公開 index.list 免登入讀取，失敗沿用報告 maList；週／月存 index_configs.timeframe_mas，需先套用 SQL；無獨立審查。

## 圖表均線與個股均線參數雙向同步（股票）
自我審查：1D/1W/1M 的 SMA 即個股參數（自動儲存、上限 4、鎖定線保留、首次不同時詢問）；週／月存 stocks.timeframe_mas，需先套用 SQL；無獨立審查。

## 突破達成率警示卡 v2
核對封存交易日、前視邊界及 40 日走勢統計；驗證舊快照相容、手機表格捲動，背景資訊不改變提醒等級。

## 全市場潛伏 v2
美股加入校準後的 20 日均額門檻，台股門檻不變；分市場自上線日起另建 v2，舊版不回寫。

## 台股成交量顯示整張與零股
自我審查：測試 999／1,000／29,738,013 股、個股圖與選股／自選；計算、網址門檻及原始股數不變。

## fundamentals.yml 外部排程文件
自我審查：核對觸發端點、最小權限、回補時段與 Actions 驗證步驟；未改 workflow 或實際設定外部排程。

## MOPS 損益回補離峰與請求節奏
自我審查：沿用 03:37 排程，回補窗口、實際 POST 冷卻、間隔及單次重試均受原預算與截止時間限制；新增離線測試，CI 待驗證，無獨立審查。

## 原物料與匯率的日線更新
已自行核對來源時區、排程與公開快照，並用離線測試驗證保留舊價與日期。尚無獨立人工審查。

## Taiwan IFRS history backfill
Primary self-review. Verified 20-stock target coverage, four official MOPS Q4 reports, and an idempotent replay that preserves every stored cell from 2015 onward.

## Taiwan FinMind interest expense
Primary self-review. Verified signed cash-flow derivation, source protections, resumable CF-only updates and a 30-stock replay against copied records.

## Chart history on page resume
Primary self-review. Targeted browser regressions cover interrupted history, manual retry, retained drawing and zoom, and visible-card concurrency.

## Notification chart reload
Primary self-review. Added a browser regression for notification navigation from a previously opened chart and reloading the requested stock.

## 2026-11-30 Cloud watchlist recovery
Primary self-review. Verified additive cloud restore and account isolation in targeted Vitest and the mocked recovery flow on desktop and mobile Chromium and iPhone WebKit.

## 2026-11-29 Taiwan monthly revenue
Primary self-review; rollover fixtures, same-month guard, per-symbol isolation and reporting coverage UI added after user review. CI evidence in PR; no independent sign-off.

- Screener average turnover and financial quality gates: offline boundary, reasons and 390px WebKit regression; no independent review.

## 2026-11-29 Official Taiwan annual EPS
Primary self-review. Tested historical Q4 retention and YoY, offline EPS updates and idempotence, and conservative P/E eligibility against public snapshots.

## 2026-11-29 US segment parser coverage
Primary self-review. Replayed 41 SEC filings and checked comparable concepts, rounding, dimensions and the offline cache migration.

## 2026-11-29 US operating segments cache
Primary self-review; offline cache validation, mocked incremental/blocked SEC requests and parser regression tests; local full checkout unavailable, CI pending.

## 2026-11-28 Holdings principal
Primary self-review; no independent sign-off. Principal, storage/sync and 390px WebKit tests added; CI and screenshot evidence in PR (local checkout unavailable).

## 2026-11-27 Holdings live quotes
Primary self-review. Replayed official MIS trades through position, account, and market totals. Verified subscription cleanup, close-based visibility, expiry, and the closing-price fallback in Vitest and iPhone WebKit.

## 2026-11-26 Holdings display
Primary self-review. Currency defaults and compact average cost verified with 99 related Vitest cases, iPhone WebKit holdings and visibility tests, lint, build, and one 390px screenshot.

## 2026-11-25 日 K 封存重試
自我審查。用兩版 ZTS 封存重現 226 根日 K 缺口，確認重抓後恢復 1,481 根且保留 SHA-256 驗證。全市場掃描可用 `scripts/diagnose-daily-gaps.ts` 重播。

## 2026-11-26 Taiwan warrant data
Primary self-review. Official reference releases and MIS order-book replay, with Python, Edge, and iPhone WebKit regression coverage.

## 2026-11-25 Screener EPS pill
Primary self-review. 103 related Vitest cases, 123 Python tests, lint and build passed.

## 2026-11-27 Conservative PE AI
Primary self-review. Verified public evidence, owner-only REST, free-tier opt-in, partial publication and weekly rotation. [390px iPhone WebKit screenshot with test data](docs/screenshots/conservative-pe-ai-390.png)

## 2026-11-24 Chart loupe and opening quote
Primary self-review. 85 related Vitest cases, 9 mobile Playwright regressions, lint and build passed.

## 2026-11-24 Alert delivery and stock links
Primary self-review of VAPID token reuse, notification navigation fallback, and Discord stock links.

## 2026-11-23 Drawing loupe and financials header
Primary self-review of touch placement, endpoint editing, and the shared stock header layout.

## 2026-11-23 Shared LINE ID token verification
Primary self-review. 142 targeted Vitest cases, 34 native PostgreSQL tests, 15 account-permission tests, lint, build and both Deno checks passed.

## 2026-11-23 Email statement sync
Primary self-review. Owner-only 「Email 對帳單」 account method + status panel; trades come from statement-sync (Cloud Run) and apply via atlas_statement_apply (one transaction with replaceAccount).
Verified: native-PG SQL suite, Python parser/service tests, statement-handler Vitest, statement-sync/holdings/sinopac e2e on desktop/mobile Chromium.

## 2026-11-23 Financial statement EPS grades
Primary self-review. Vitest 33 tests and 390px mobile Chromium 3 cases passed.

## 2026-11-20 Per-list notifications (均線／畫線)
Primary self-review only. `atlas_alert_settings` + `alerts.settings.*`; breakout runner filters MA/drawing alerts by list once per run (absent = all lists, baselines never pruned by settings); UI in 我的 › 清單.
Verification: pytest list_notifications/runner/watchlists, Vitest alert-settings/settings-handler/unified-lists, e2e-site unified-lists etc. on desktop/mobile Chromium; WebKit unavailable here.

## 2026-11-20 Unified 清單 and chart-star 加入清單
Primary self-review only; no independent sign-off. 我的 › 清單 shows groups, saved watchlists and chart favourites over the existing stores (no data migration); the chart star opens an optimistic multi-list picker; group joins reuse the ticker's single MA row or the ma-selector picks.
Verification: lint, typecheck, `tests/unified-lists.test.ts`, `tests/ui-routes.test.ts` and the related e2e-site specs on desktop/mobile Chromium; WebKit could not be downloaded in this container.

## 2026-11-10 Site review polish: 我的 account card, screener toolbar and CSV export
Primary self-review only; no independent sign-off. Presentation-only CSS/markup for the 我的 account card and heading, pinned 台股/美股 chip labels, short phone search placeholder, tab-bar marker, search-row glyphs, Open Graph tags; new `screenerCsv` export (formula-injection guarded) with unit tests.
Verification: lint, typecheck, Pages build, `tests/screener-csv.test.ts`, and the related e2e-site specs on desktop/mobile Chromium; `workspace-refinements.spec.ts:6` (header 124.3px vs 124) and the non-CI `site.spec.ts` landing tests fail identically on unmodified main in this container. WebKit not run locally.

## 2026-11-10 PR review: one shared MA row per normalized ticker
Implementation: overwrite the grouped ID or reuse the dormant ID, convert group membership without deleting MAs, explicit parameter deletion, legacy ungrouped-first reads in Atlas/Python, and guarded cleanup/retry; 2408.TW/AGM/TSM were fixed separately by the maintainer, with no production SQL in this PR.
Verification: code/test updates submitted for Atlas typecheck/lint/Vitest/build/Pages, Playwright site desktop/mobile Chromium (WebKit CI), and Python monitor/report checks; actual CI pass/fail is reported in the PR, not inferred from historical records.

永豐唯讀同步：primary self-review，沒有獨立簽核；owner/IAM/共享密鑰、Decimal、CAS、跨 instance 限流及 API 唯讀邊界已檢查。
部署步驟見 sinopac_sync/README.md；所有 broker／Google／資料庫測試用假回應，沒有連線永豐、部署或執行 SQL。
相關 Python、TypeScript、Playwright、lint、build 的實際結果列於本次 PR；本 PR 接續尚未合併的 #250。
## 新增持股帳戶方式簡化（2026-11-08）

Primary self-review only；沒有獨立簽核。新增表單只分 API 自動同步與匯入 CSV。CSV 自填名稱、選台股／美股／加密貨幣，存 broker=other；MEXC API 沿用原連線與成本確認，存 broker=mexc。永豐台股即將推出且按鈕停用，永豐美股明示匯入 CSV。

既有帳戶的 broker／kind／currency 不變，未改 schema、後端驗證或正式資料。ImportHoldings 邏輯完全保留；測試改用新的建立入口，保留 mapping、交易紀錄重建、成本確認、權限與同步斷言。操作與390px截圖見 [HOLDINGS_ACCOUNT_METHODS.md](docs/HOLDINGS_ACCOUNT_METHODS.md)。實際測試計數列於 PR；只推 PR，不合併或部署。

顯示格式修訂：金額／盈虧兩位；價格≥1兩位、<1四位有效數字。原值保留於title與明細，計算／儲存／加總未變。
相關格式與持股測試、lint、build及假MEXC格式瀏覽器案例驗證；只有primary self-review，無獨立簽核。

## 持股精簡、刷新保留與分區總計（2026-11-08）

從最新main `36ba6a42a8` 開 `codex/holdings-compact-retained-values`。只有primary self-review，沒有獨立簽核；不合併、不部署、不操作正式帳戶。API、Supabase程式／SQL、帳號授權與資料格式不變。

可重現的BB缺價路徑：合法ticker批次暫缺單一代號時，原前端整份替換connection.quotes；revision短暫不同又會遮蔽原報價。現在以同帳戶RAM合併，刷新中／單次缺價保留原價、盈虧及原報價時間，新值才替換。新Key與斷線不帶入舊報價。一般公開報價和FX也保留。沒有取得正式事件的私人回應，不宣稱已證實BB現場每個時間點的根因。

股票／現貨一列一檔，全部成本、今日損益、來源、隱藏操作可展開；合約精簡四欄，更多保留張數、保證金與完整單位。資料先於操作，連線設定預設收合。美股區包含美股券商／加密現貨／合約equity，台股獨立TWD；equity只加一次，權益本金=equity-account.unrealized，不使用名目本金或重加逐筆PnL。USDT只有在原兩組TWD匯率都可用時換算，否則分列，日期註明。失敗合約保留在持倉區，但總計明示排除。缺價仍列已知成本，盈虧百分比未知。

驗證：npm ci、tsc、lint、build通過，完整Vitest164檔／2,156項通過。持股／MEXC／隱藏設定完整Playwright桌機與390px兩引擎93項、375px兩引擎62項全過。BB測試涵蓋進行中、合法成功卻缺報價、後續恢復；合約測試涵蓋刷新保留、失敗排除總計。新總計規則已取代原「合約不入總值」測試，仍精確驗證現貨小計、文件與時間不變。首輪舊提示文字斷言已修正後重跑全檔，沒有skip或提高timeout。

截圖皆為假資料與模擬裝置，位於 [screenshots/holdings-compact](docs/screenshots/holdings-compact/)。擷取時重設真正的捲動容器，檢查首筆不是負座標，並要求第五筆仍在手機可見範圍內；補拍時真實首屏斷言先抓到第五筆超出約13px，縮小卡片內距後同一斷言於五種環境10項全過，沒有放寬測試；共15張截圖。非實機iPhone驗證。部分上游價格本來就不是即時，沒有增加輪詢或報價來源。WorldAssetsView不是BB持股取價路徑，未改其行情行為。此次僅需前端發布，無新SQL或後端部署步驟。

## MEXC 合約高精度與自動唯讀載入（2026-11-08）

從 main `bb9bb3a112`（#245已合併）開 `codex/mexc-futures-refresh-precision`。只有primary self-review，沒有獨立簽核；只交付PR，不合併、不部署、不執行SQL、不觸發正式workflow、不發通知、不讀真實帳戶。

來源小數超過18位以BigInt捨入（半值遠離零），科學記號與正負PnL有回歸測試，槓桿仍嚴格為整數。無效的選填unRealizedPnl改用原fairPrice公式，計算成功不列入skippedPositions；診斷仍只有固定field及安全欄位名，沒有私人數值。畫面PnL最多8位。

新增holdings.mexc.futures，只讀合約，沿用雲端授權、AAD解密、唯讀權限檢查、最終撤權與換Key／中斷連線檢查。新手動SQL提供跨Edge實例的每帳戶30秒獨立限流及密文讀取／驗證RPC；只保存額度metadata，不寫現貨文件、syncedAt、snapshotId或holdingRevision，不占現貨同步額度。頁面可見時首次讀取、每60秒刷新；隱藏／離頁不發新請求，手動同步取代較舊請求結果。失敗保留上次成功值與資料時間，切換身分不帶入新帳號，全部只在RAM。

實測：npm ci、tsc、lint、Deno check／lint、production及Pages build通過；完整Vitest163檔／2,145項、MEXC專項5檔／160項全過。MEXC全檔Playwright桌機／390px Chromium／iPhone WebKit48項、375px兩引擎32項全過；最後補拍能看到時間與保留提示的畫面，重跑該案例5項全過。第一輪發現測試選舊導覽名稱、舊訊息及把合約GET算入現貨同步次數，已修正檢查並完整重跑；沒有skip、提高timeout或放寬現貨修訂／持股總計斷言。

SQL以pglast驗證9個statement與PL/pgSQL語法，並以fake relational handler測授權、獨立限流、跨owner、撤權、換Key與斷線競態；未執行SQL，因此不宣稱已驗證正式RLS或資料庫部署。維護者須先套用新增SQL，再重新部署user-settings，最後發布Atlas；無新環境變數、不更換主金鑰。

[完整說明與操作順序](../docs/ATLAS_MEXC_FUTURES.md#高精度來源與獨立合約讀取2026-11-08)、[測試與SHA證據](../docs/research-verification/mexc-futures-refresh-20261108.json)。[桌機](docs/screenshots/mexc-futures-refresh/desktop-auto-load.png)、[390px WebKit](docs/screenshots/mexc-futures-refresh/iphone390-auto-load.png)、[375px WebKit失敗保留](docs/screenshots/mexc-futures-refresh/iphone375-retained.png)，同資料夾另附兩種手機引擎；全為假資料與模擬裝置，非實機iPhone驗證。

## MEXC 合約缺漏欄位、精度與逐筆隔離（2026-11-08）

從最新main `b65eea0b46` 開 `codex/mexc-futures-position-resilience`。只有primary self-review，沒有獨立簽核；只開PR，不合併、不部署、不執行SQL、不讀取真實MEXC帳戶。

unRealizedPnl有值（含零）沿用，缺少／null／空字串才依fairPrice、優先全精度均價及張數×contractSize推算多空損益。金融運算全程BigInt，推算盈虧最後四捨五入8位，幣數18位，循環比值也可捨入；來源損益原精度保留。缺少、零或負強平價回null。單筆state／方向／模式／財務欄位不合法只略過計數，逐筆通過原契約後合併；全數略過有明確提示，整份容器或上游來源錯誤仍維持unavailable。

診斷增加固定field與最多40個安全positionKeys，未知鍵名遮蔽為[other]；單元測試掃描日誌確認沒有欄位值、幣名、金額、持倉ID或Key。現貨、skippedAssetNames、唯讀授權／加密／RPC、9秒期限、20檔逐代號、並行4、2 MiB及原有8 MiB全清單備援保持不變。

實測：tsc、Deno check／lint、完整Vitest162檔／2,112項（合約專項73項）、lint與production build通過。MEXC全檔Playwright桌機／390px Chromium／WebKit42項、375px兩引擎28項，合計70項全部通過。新增375px案例先取摘要再等到匯率更新，首輪2項失敗；補上既有案例相同的匯率就緒斷言後完整重跑通過，原整段總計相等斷言、10秒expect及60秒case timeout都保留，沒有新增skip。

[計算／診斷／部署說明](../docs/ATLAS_MEXC_FUTURES.md)、[測試與SHA證據](../docs/research-verification/mexc-futures-resilience-20261108.json)。[桌機](docs/screenshots/mexc-futures-resilience/desktop.png)、[390px Chromium](docs/screenshots/mexc-futures-resilience/chromium390.png)、[390px WebKit](docs/screenshots/mexc-futures-resilience/iphone390.png)、[375px Chromium](docs/screenshots/mexc-futures-resilience/chromium375.png)、[375px WebKit](docs/screenshots/mexc-futures-resilience/iphone375.png)全是假資料與模擬裝置，非實體iPhone／正式帳戶驗收。現行官方文件雖有unRealizedPnl欄位，本次兼容實際缺漏；沒有宣稱已讀到使用者真實回應。

## MEXC 合約逐代號讀取、跳過資產名稱與隱藏持股（2026-11-07）

只做 primary self-review，沒有獨立簽核；不合併、不部署。合併後須重新部署 Edge Function `user-settings`。

1. 合約：正式記錄 `futures-detail` `response-size-or-empty` 來自不帶參數的 `contract/detail/country` 全清單超過 2 MiB。改為只讀持有代號的 `?symbol=`（detail 與 ticker），同時最多 4 個；超過 20 個代號才回到兩個公開全清單並只對它們放寬為 8 MiB。固定 origin、GET、redirect error、9 秒共用期限、嚴格解析與不含代號的診斷不變；首個失敗即中止其餘請求並只記一筆。新增回歸測試：全清單超過 2 MiB 時舊實作為 unavailable、新實作為 ok 且不呼叫全清單。官方頁面因工作環境網路封鎖未能直接開啟，以搜尋索引的官方頁面確認參數，見 `docs/ATLAS_MEXC_FUTURES.md`。
2. 跳過資產名稱：connect／sync 回應新增 `skippedAssetNames`（原始名稱、最多 20、去重、去除控制／格式字元、40 字元），前端驗證後只放記憶體並顯示於原提示；伺服器 `asset-skipped` 記錄不變，不進 RPC、DB、status。原測試「回應不含名稱」依新需求改為「只在該回應、不在記錄／RPC／DB／status／URL／瀏覽器儲存」。
3. 隱藏持股：卡片「隱藏」、帳戶「隱藏設定」（小額門檻、USDT）、收合「已隱藏 N 檔」。總計、市場小計、帳戶小計與匯率提示只用可見列；持股文件不變。偏好經 `userStorage` 存 `holdings-visibility-v1`（cloud 也存在本機帳號空間，只含帳戶 id＋代號＋規則），限制見 `docs/ATLAS_HOLDINGS.md`。

實測：`npm ci`、完整 Vitest 161 檔／2,079 項、lint、`tsc --noEmit`、build 通過；Playwright `mexc.spec.ts`、`holdings.spec.ts`、新 `holdings-hide.spec.ts` 於 desktop-chromium 與 mobile-chromium 共 50 項通過（`--trace off`），375px 無水平捲動，截圖 `docs/screenshots/holdings-hide/mexc-hidden-375.png`。本機只有 Chromium，iPhone WebKit 交由 CI；皆為模擬，不是實體裝置驗證。

## 清單上一檔／下一檔與主要頁面保留狀態（2026-11-07）

只做 primary self-review，沒有獨立簽核。分支 `claude/list-nav-page-state` 從最新 main 建立，只推 PR、不合併或部署。

**清單脈絡**：選股結果（含連續圖表）、名單變化、自選行情與圖表、清單追蹤結果／新入選／出榜、突破訊號組別、題材與產業成分股、世界指數、原物料／匯率、債券 ETF、持股開啟個股時，傳入「目前顯示順序（篩選、排序後全部，不只虛擬化可見列）＋清單名稱」。脈絡只存在本次頁面記憶體（`src/app/listContext.ts`），history state 只放不透明鍵；URL 仍是 `page=chart&symbol=…`，重新整理或分享連結沒有脈絡、不推測。圖表（K線／價量／研究）與財務頁顯示「‹ 上一檔｜第 N／M 檔 · 名稱｜下一檔 ›」，保留目前週期與分頁，首尾停用；桌機 `[`／`]`（輸入框、textarea、contenteditable 內不作用）；手機只在清單列水平滑動，不碰圖表畫布。切換以 replace 更新紀錄，瀏覽器返回直接回清單。搜尋開啟沒有清單列。

**主要頁面保留**：自選、我的、市場三分頁、選股首次造訪後保持掛載（`src/app/KeptPage.tsx`）。隱藏頁渲染在脫離 document 的容器，因此沒有重複 id／標籤／測試選擇器，也不暴露給輔助技術；殼層不再重新渲染隱藏頁，依賴其他 store 的請求以 `useWhileActive` 凍結到返回時。即時報價訂閱、MEXC 計時與自動同步、突破訊號 focus 重新整理、對話框焦點陷阱與 Escape、頁尾說明 portal 都依 `usePageActive()` 停止；返回時依原有新鮮度規則（報價 20 秒重用、MEXC 5 分鐘）處理。內層捲動（選股清單等）與 `<main>` 捲動按頁記錄、同一檢視才還原；同頁換市場／群組／檢視仍回頂端。底部導覽重新開啟各頁最後路由（與原 `lastMarketSection` 合併為 `src/app/routeMemory.ts`；題材詳情仍不重開）。在目前頁再點一次：路由非預設時回到預設（清條件、預設群組或清單總覽，重新掛載該頁、回頂端、replace URL）；已是預設只回頂端。不刪任何自選清單、策略或雲端設定。

**測試修改**：`screener-filters.spec.ts` 原「temporary filters reset across groups, markets and fresh visits…」改名並改為新規則：群組／市場切換仍清條件、新造訪與重新整理以 URL 為準、經導覽離開再回來保留、再點選股重設；舊偏好仍不還原。新增 `e2e-site/list-navigation.spec.ts` 5 項（順序與首尾停用、週期／價量分頁保留、鍵盤或滑動、財務頁與搜尋、篩選＋捲動經返回與導覽保留後重設、自選清單保留後回總覽、隱藏期間以 Playwright clock 快轉逾 4 分鐘並觸發 focus／visibility，無資料請求與輪詢），單元測試 `tests/list-navigation.test.ts` 7 項。

**實測**：npm ci；完整 Vitest 161 檔／2,044 項、lint、typecheck、production build 通過。整套 e2e-site 於桌機＋手機 Chromium 754 項：745 通過、4 skipped、5 失敗；失敗為 `site.spec.ts` 兩項（預設首頁為自選而非大盤，兩專案共 4 項）與手機 `workspace-refinements` 標頭高度 124.30 > 124，三者在未修改的 main 原始碼上以相同方式失敗，與本次無關、未修改。rebase 到最新 main 後重跑相關 172 項（新增 spec、選股全部、控制台、自選、圖表、導覽、休市）全部通過。

**限制**：清單脈絡是開啟當下的快照，之後清單內容變動不回寫；切到不在清單內的股票時隱藏清單列。隱藏頁若遇帳號切換等全站事件，只在返回時重新讀取。iPhone WebKit 本機未安裝，交由 CI；Playwright 為模擬裝置，非實機。[手機清單列](docs/screenshots/list-nav/chart-list-bar-375-mobile-chromium.png)。

## PR #240 修訂：根目錄匯入與保守三日比較（2026-11-07）

只更新原PR，沒有合併PR、dispatch、部署或寫正式archive。一般merge main `6e279a94bf`（#241），merge commit `aaeb4e0318`；REVIEW_PACKAGE前置段落衝突保留雙方紀錄，沒有rebase／force-push。只有primary self-review，沒有獨立簽核。

先重現根目錄`import report_metrics`的ModuleNotFoundError，再修正market_sessions的package／script匯入。repair_kline_archive依`__package__`選相對或直接匯入，維持模組實例一致。5項獨立程序回歸移除PYTHONPATH，涵蓋report_metrics、scripts.market_sessions、scripts目錄匯入、修補工具package匯入及兩種CLI --help，避免整批測試的sys.path改動掩蓋每日報告問題。

仍只從最近前後各兩個官方交易日取證；三日須不同日期、前後各至少一日，所有archive/official比值都在1±0.5%內才准factor=1。factor≠1維持完整四日／前後各兩日與原穩定度、中位數、反向調量；不足或不穩定仍跳過。合成archive測試核對三日稽核、官方價量原值及既有列不變。

完整Python **1,991通過、182子測試通過**；原有選跑7,000檔效能案例另行啟用也通過，合計1,992個案例已驗證，未新增skip。apply161.241秒、verify94.237秒，原300秒限制不變。CI同方式單獨執行test_report_metrics.py的41項也通過；匯入／補檔／報告專項71項及19子測試通過。前端完整單元、lint、build與actionlint實際結果見[修訂驗證總表](../docs/research-verification/official-repair-revision-verification-20261107.json)，不沿用初版計數冒稱本次結果。

固定archive `62bd86a6e7fcde3572c56aa607eed5018a0cfe68`，新舊規則皆以apply=False／offline=True共用32份來源，各跑前後全量verifier；41,573年檔、9,796,080列的內容、tree及來源快取均不變。2021-04-06新增1,727→1,743、跳過495→479；2025-08-01新增1,783→1,823、跳過247→207。原3,510筆候選逐列不變，新增56筆皆三日原值，調基仍661／216檔。初版與此次重取來源僅2021-04-06的1,019筆TWSE來源URL改用已核准官方等價路徑，價量／factor／比較值與跳過名單相同；本次新舊比較使用同一快取。

[完整前後對照與新增56筆佐證](../docs/research-verification/official-backfill-three-comparisons-20261107.json)、[操作與限制](../docs/ARCHIVE_OFFICIAL_REPAIR.md)。初版3,510列寫入／刪除／還原演練及25項瀏覽器紀錄仍保留為歷史，本次沒有將新計畫寫入任何正式封存。

## PR #240 初版紀錄：官方封存修補、完整還原及休市佐證（2026-11-07）

一般 merge 已合併 #230 的 main `0f42fef0b`，merge commit `cdd648d7f`；沒有另納入 #230 分支、rebase 或 force-push。只有 primary self-review，沒有獨立簽核。只推程式與證據 PR，沒有正式 archive 寫入、dispatch、合併或部署。

官方 MI_INDEX／TPEx dailyQuotes／MI_5MINS_HIST 依日期與欄位解析，四個最近官方交易日的 archive/official 比值檢查後才補缺列；不覆寫既有列。零量／缺價統一跳過，指數無量保留未知。CSV／index／manifest／backfilled audit 沿既有 writer，factor 與比較入稽核。TW 10/23 指定零量平盤用固定2214±1%保護；先 staged驗證、完整備份/fsync，再搬入。恢復先驗Git原件blob及整tree；原歷史驗證只增加全部內容精確回到指定刪除Git parent的窄例外，美股／其他日期不能借新reason刪除。

四個官方空行情日加入嚴格雙來源seed並從缺漏名單移除；交易證據否決、未知量保護保留。10/23刪列後仍有已查核證據，前端投影cache v6、raw cache不改。日週月聚合與實體刪列前後資料序列相同。新增workflow預設dry-run/read權限；備份artifact成功後，apply=true才可用獨立write job精確tip驗證再非force推送。#236跨event取代修正與新producer故障／取消備援均覆蓋。

實測：完整Python1,982 passed＋168 subtests；修補專項21項、獨立壓力案例1項通過（apply161.493秒、verify92.126秒，原300秒限制）。完整Vitest159檔／2,029項、lint、build、actionlint通過；一輪並行重負載的SEC舊案例5秒timeout，等重負載結束後以單worker完整通過，未改timeout／斷言或新增skip。桌機／390px Chromium／iPhone WebKit15項及375px兩引擎10項，共25項瀏覽器通過；為模擬裝置。21次取消按當時存在run回放0通知。

固定完整快照41,573年檔／9,796,080列，唯讀dry-run前後verifier通過。無remote完整副本新增3,510列、刪2,214列、還原2,214列；4,430個檔案與刪前內容tree逐位元組一致，Git tree均為 `f1a5b15680b895346066bf0d4f2e2577da574b9d`。原快照保持乾淨。[操作與端點](../docs/ARCHIVE_OFFICIAL_REPAIR.md)、[驗證總表](../docs/research-verification/official-archive-repair-verification-20261107.json)、[全量演練](../docs/research-verification/official-repair-rehearsal-summary-20261107.json)。原始演練恢復檔另打包留在工作區，不能當作正式dispatch的恢復artifact。

## 選股：本益比河流分位篩選（2026-11-07）

只做 primary self-review，沒有獨立簽核。新增篩選條件 `per:min:max`：目前本益比在該股自己歷史本益比中的百分位（0–100，含上下限），預設選項對應河流圖 P10／P30／P70／P90。演算法沿用個股頁 `buildPeRiver`（同一 EPS TTM／年度備援、發布延遲、PE>200 與虧損排除、百分位定義），不另寫一套。

全市場分位由 `scripts/build-pe-river.ts` 在 Atlas 每日建置時預先計算：讀 `docs/report/financials/*.json` 與永久封存（`archivePeriod` 週線，與瀏覽器同一休市日排除），輸出 `valuation/pe-river-{tw,us}.json`。封存只有 2021 年起，個股頁另併 Yahoo 較早週線，因此兩者分位可能略有差異，篩選說明與檔案 `basis` 都明示。封存 checkout 或計算失敗時保留上次部署的檔案，兩個步驟都有 id 並列入部分失敗通知。

沒有河流（歷史不足、外國發行人、幣別不符）或沒有目前本益比（虧損、EPS 趨近零、無近期 EPS）的股票一律不入選；檔案載入中或無法取得時顯示明確狀態，不顯示未篩選結果，套用鍵在範圍無效或資料不可用時停用。已存自選清單（瀏覽器與每日 collector）同樣讀取此檔，缺檔時沿用既有「保留上次清單」行為。

實測：完整 Vitest 161 檔全部通過（新增 9 項單元測試）、lint、typecheck、build 通過；桌機／手機 Chromium 30 項瀏覽器回歸（含新 3 項）通過，本機未安裝 WebKit，交由 CI。以真實財報與封存抽樣（2330.TW、2317.TW、1101.TW、AAPL、NVDA）驗證腳本輸出；全市場執行時間待 CI 實測。

## PR #230 合入 #236 後的部分失敗通知整合（2026-11-07）

一般 merge 最新 main `63f4236aa`，merge commit `788be46ff` 保留兩個 parent；REVIEW_PACKAGE 的文件衝突保留雙方紀錄，沒有 rebase 或 force-push。只做 primary self-review，沒有獨立簽核。

發布衍生休市證據步驟新增 `id: archive_closure_publish`，並將原步驟名稱加入 `collect_notification_outcomes` 的 `NOTIFY_STEP_NAMES`。原 `continue-on-error`、執行條件與 job 結果不變。回歸測試補強所有 producer 的 soft-failure ID 必須納入映射，並實際驗證發布步驟 outcome=failure／conclusion=success 時能輸出正確部分失敗摘要。

先重現原 `test_all_producers_notify_without_altering_review_workflows` 失敗，再驗證指定三檔 45 項全部通過（failure notifications 13、cancelled policy 12、market closures 20）；全部 workflows 的 actionlint 1.7.12 通過。完整 Vitest 159 檔／2,025 項、lint、build、diff check 通過。未放寬斷言或新增 skip／timeout。只推回原 PR，不合併 PR、不部署、不 dispatch 正式 workflow。

## PR #230 再修訂：交易日資料缺漏保護（2026-11-07）

本節取代下方前次的2021-04-06休市判定。只做primary self-review，沒有獨立簽核。一般merge最新main，保留已合併#235與原導頁／匯入測試修正；不rebase／force-push。

XTAI／XNYS先判日曆日。交易日須「主要指數缺列＋≥95%有效普通股零量平盤」才判臨時休市，且官方當日資料可否決；正量≥5%／50檔與原覆蓋門檻不變。2021-04-06官方^TWOII保留，改列missing-session-data；10/23、10/26結果不變。舊index-only政策撤銷，前端嚴格驗日曆／雙證據，完整行情投影cache升v5；raw年檔不動。

唯讀掃描固定archive `62bd86a6e7fcde3572c56aa607eed5018a0cfe68`，7,689代號、41,507年檔、9,780,006列、0無效OHLC，103.851秒；只有10/23含2,214筆疑似休市占位列。新[缺漏報告](../docs/research-verification/market-data-gaps-20261106.json)列6個TW歷史疑點，其中4/6與2025-08-01有TPEx佐證；另外4日待核對臨時休市／日曆差異。US既有範圍內0日，跨日後最新11/6尚未封存另列尾端。各日普通股缺列檔數與限制見[方法及摘要](../docs/MARKET_CLOSURES.md)、[ADR-029](docs/architecture/ADR-029-market-closed-session-projection.md)。掃描前後archive乾淨，無修復／推送／刪除。

本機相關Python套件336項通過（最後休市專項20項重驗），breadth pytest27項通過；完整Vitest157檔／1,973項、lint、typecheck、一般與Pages建置通過。受影響桌機／390px Chromium／WebKit 63項、375px兩引擎18項，共81項瀏覽器通過。沒有新增skip、放寬斷言或增加timeout。日曆套件移到universe-full掃描前安裝，archive review也安裝相同既有版本範圍；新的掃描ID可由#236收集部分失敗。全部workflow actionlint通過。

[4/6桌機](docs/screenshots/market-closures/calendar-gap-desktop.png)、[390px Chromium](docs/screenshots/market-closures/calendar-gap-chromium390.png)、[390px WebKit](docs/screenshots/market-closures/calendar-gap-iphone390.png)、[375px Chromium](docs/screenshots/market-closures/calendar-gap-chromium375.png)、[375px WebKit](docs/screenshots/market-closures/calendar-gap-iphone375.png)為離線fixture，不是實體iPhone或正式即時行情驗收。只更新原PR，不合併、不部署、不觸發正式workflow、不通知；永久行情／財報、突破快照與前瞻CSV未改。

## PR #230 前次修訂紀錄：股票成交證據優先（2026-11-06）

只做primary self-review，未聲稱獨立簽核。依使用者修正原prompt的OR規格：有效普通股正量占比≥5%或至少50檔時一律保留當天資料；指數缺列只記 `primary-index-gap-with-trading`。沒有任何股票觀測時仍可依主要指數缺列判休市，95%零量平盤門檻不變；成交證據優先處理5%／95%恰好相交的邊界。

以一般merge納入main `2e8799ba4d`（#231），交付前再合入最新main `e2ea0322c5`（#229／#232／#233），保留來源備援與取消生命週期，文件衝突保留雙方內容，沒有rebase／遠端force-push。移除bootstrap／ETF補充中繞過股票證據的單獨指數缺日判定；它們只採完整掃描的市場policy。stage與每日快照重新檢查成交，撤銷舊誤判；較新的人工查核證據不因下次快照無該日股票而被零數值覆蓋。前端嚴格驗證正量數，保留11/04，完整行情cache換版。

最新唯讀掃描archive `339f57e742d904976eefbf73b7fad506fff6d9c7`：7,689代號、41,507年檔、9,772,433列、0無效OHLC，59.225秒。普通股／ETF仍只有TW2026-10-23的2,214筆；但新回補另有^TWOII 2021-04-06一筆，當天普通股0、^TWII缺列，依指定的無觀測規則列出人工核對。因此最新完整報告是2個日期／2,215列，未把它隱藏成只有10/23。[JSON報告](../docs/research-verification/market-closure-scan-20261106.json)、[方法與限制](../docs/MARKET_CLOSURES.md)、[ADR-029](docs/architecture/ADR-029-market-closed-session-projection.md)。archive前後git status乾淨，無任何publish／修復／刪除。

實測：原相關Python套件273項通過；最後追加的成交證據保留案例以14項休市專項重驗。完整Vitest154檔／1,931項通過，lint／typecheck／一般與Pages建置通過。受影響桌機／390px Chromium／iPhone WebKit 51項、375px兩引擎16項，合計67項瀏覽器通過。未新增skip、增加timeout或放寬原數值斷言；原SEC測試在首輪高負載超時，減少並行後以原設定完整重跑通過。

合入最新main `e2ea0322c5` 後再次驗證：122項Python（休市、警示、交易時段、指數讀取器、封存）與155檔／1,942項Vitest全部通過；lint、typecheck、一般／Pages建置通過；11/04日週月保留案例在桌機、390px Chromium／WebKit、375px Chromium／WebKit共5項通過。新main的archive取消測試為每個實際請求建立獨立Response，補入休市policy請求，保留單一消費者取消不影響其他消費者的原斷言。

GitHub首輪完整瀏覽器935通過但2項舊案例失敗；實際下載artifact trace確認導頁成功旗標被另一個index相依檔覆寫，另有頁尾先於懶載入控制台出現的點擊競態。只修測試觀測與頁面就緒條件，新增新版WorldPage請求斷言，所有原斷言／timeout保留；沒有改登入、帳號或產品程式。[完整trace說明](docs/CI_FOLLOWUP_230_235.md)。修訂後兩檔27項桌機／390px Chromium／WebKit，以及14項375px兩引擎全部通過；lint／typecheck再次通過，完整CI對最後head重跑。

新增案例涵蓋11/04指數缺列但100檔股票成交時不休市、stage正常帶出11/04、scanner更正舊policy、前端日週月不排除11/04；10/23全部零量、10/26完全無股票觀測仍判休市。5%與50檔門檻均測，舊成交證據的數值在次日保留。

[桌機11/04](docs/screenshots/market-closures/index-gap-desktop.png)、[390px Chromium](docs/screenshots/market-closures/index-gap-chromium390.png)、[390px WebKit](docs/screenshots/market-closures/index-gap-iphone390.png)、[375px Chromium](docs/screenshots/market-closures/index-gap-chromium375.png)、[375px WebKit](docs/screenshots/market-closures/index-gap-iphone375.png) 是合成行情版面／截止日證明，不是實體iPhone或正式行情驗收。未改登入、Supabase、GCP、永久資料、突破舊快照或前瞻log；不合併、不部署、不執行正式workflow。

## MEXC 唯讀合約部位（2026-11-07）

Primary self-review only，沒有獨立簽核。從 main `41f87eaae` 建立，只推 PR、不合併或部署。依任務「官方文件為準」採現行 Futures V1 固定網域 `api.mexc.com`、`detail/country` 與 ticker.fairPrice；與預期的舊網域／detail 路徑差異、官方連結及欄位映射見 [合約 API 與資料隔離說明](../docs/ATLAS_MEXC_FUTURES.md)。網域固定，不接受任意 URL。

現貨來源成功驗證後，才在原有 9 秒 controller 內讀取合約；最終授權與 revision／finish 檢查仍在全部上游 I/O 之後。合約來源錯誤一律成為該區塊 no-permission／unavailable，現貨照常完成。缺 CONTRACT_ACCOUNT_READ 時不發合約請求。僅固定 GET、2 MiB、redirect error；金融數字以原 JSON token 保留精度，張數換幣數使用精確 BigInt，負數只允許未實現盈虧。獨立回應驗證器與帳戶 RAM 狀態不進 RPC、SQL、holdings document、持股總值或資產配置。

診斷只記允許的 step／HTTP status／固定 reason／有效 code／白名單訊息。測試涵蓋實際 handler 的簽名與 headers、權限／HTTP／success:false／無回應 transport 的9秒期限、精度、部位限制、欄位與診斷隱私，以及手動／自動同步、狀態文字、總計不變與手機無溢出。首輪新增測試修正了可見文字對 textContent 的比較差異，及匯率晚到造成的基準就緒問題；沒有放寬金額或溢出斷言、沒有增加 timeout 或 skip。

驗證通過：npm ci；完整 Vitest 158 檔／2,017 項，合約與 RAM 專項49項，完整 MEXC 三引擎39項，375px Chromium／WebKit新增合約4項，lint、production build。

沒有使用真實 Key、私人 MEXC 帳戶或正式資料庫；只對官方公開端點做相容性與大小檢查。Playwright 為模擬 iPhone。畫面：[桌面](docs/screenshots/mexc-futures/desktop.png)、[375px WebKit](docs/screenshots/mexc-futures/iphone375.png)。

## MEXC 特殊資產名稱跳過與計數（2026-11-07）

Primary self-review only，沒有獨立簽核。分支從 main `799fa85d2` 建立，只推 PR、不合併或部署。MEXC 非零餘額名稱先轉大寫，再套用原本的 ASCII 英數 1–20 字元規則；不合法或正規化後重複的項目跳過並計數，重複保留第一筆、不加總，零餘額不計。全部跳過仍回成功空清單。金額格式、來源大小、持股上限、唯讀權限、加密與授權檢查不變。

`connect`／`sync` 成功只額外回 `skippedAssets` 數字，沒有送入 RPC 或資料庫。前端於個別帳戶的 RAM 顯示指定提示，涵蓋手動與自動同步，正常後續同步或中斷連線清除。`validateMexcState`、SQL 及全站持股代號規則保持原樣。安全摘要每次解析一行，固定 `reason: asset-skipped`，`reasons` 分開統計 `asset-invalid`／`asset-duplicate`，僅附固定分類；測試確認無資產名稱、餘額或 Key。行為與範例見 [MEXC 說明](../docs/ATLAS_MEXC_SYNC.md)。

驗證：乾淨 npm ci，Vitest 156 檔／1,977 項，MEXC 專項 75 項，桌面 Chromium／手機 Chromium／iPhone WebKit 共33項，lint 及 production build 通過。沒有呼叫真實 MEXC 帳戶或正式資料庫，沒有修改 SQL 或進行部署。WebKit 為 Playwright 模擬。

## MEXC 同步診斷、回應與期限提醒（2026-11-06）

Primary self-review only；沒有獨立模型簽核。從最新main `2e8799ba4d` 建立 `codex/mexc-sync-diagnostics`，與PR #230無相依；交付前一般merge納入最新main `e2ea0322c5`，保留#229／#232／#233，僅REVIEW_PACKAGE前置段落衝突，兩邊內容皆保留。只推PR，不部署、不執行SQL、不查正式資料庫、不呼叫真實MEXC帳戶。既有授權、AES-GCM／HMAC、private表／RPC、持股成本與同步頻率不變。

[操作、官方依據與維護者部署順序](../docs/ATLAS_MEXC_SYNC.md#2026-11-06-同步診斷與金鑰期限修訂)、[ADR-020](docs/architecture/ADR-020-mexc-read-only-holdings.md)。三個官方端點目前範例為裸物件／ticker陣列；apikey／accessKey兩別名保留。code:0 envelope是兼容修正，尚未觀察到正式帳戶回應，不能宣稱它就是根因。官方有寫入權限的範例仍須拒絕；free＋locked、不重複available、18位精度與上限仍嚴格。

失敗診斷只有step／status／topLevelKeys／固定reason，4xx或含code時才可有數字code／安全msg。未知鍵名與非白名單msg遮蔽；連parser失敗也使用實際HTTP外層鍵名。不得記錄URL／query／簽章、原始例外、Key／Secret、資產／數量／餘額或owner。單元測試逐一掃描全部warning及allowed-key集合，含上游惡意回顯與未知內部回應。成功不產生日誌。

失效訊息依帳戶留在RAM，重讀狀態也保留；不清空上次持股、成功時間或密文。成功更換／同步／斷線才清除該帳戶錯誤，其他帳戶不受影響。connectedAt滿80日提醒未綁IP約90日期限，是提示而非精確到期日。

實測：npm ci、lint、typecheck、Deno check／lint、一般與Pages建置通過；完整Vitest155檔／1,954項通過。桌機／390px Chromium／iPhone WebKit的mexc＋holdings共57項通過；375px兩引擎的mexc共18項通過，總75項，無新增skip、放寬斷言或增加timeout。前端只新增本次提醒／帳戶錯誤狀態，沒有修改登入或設定API傳輸。

[失效：桌機](docs/screenshots/mexc-diagnostics/mexc-key-expired-desktop.png)、[375px Chromium](docs/screenshots/mexc-diagnostics/mexc-key-expired-chromium375.png)、[375px WebKit](docs/screenshots/mexc-diagnostics/mexc-key-expired-iphone375.png)；[期限提醒：桌機](docs/screenshots/mexc-diagnostics/mexc-key-age-desktop.png)、[375px WebKit](docs/screenshots/mexc-diagnostics/mexc-key-age-iphone375.png)。同資料夾另附390px兩引擎與其他375px截圖。全部為假帳戶／假持股／假Key，不是實體iPhone或正式連線認證。

合入最新main後再驗：完整Vitest156檔／1,965項、typecheck、一般與Pages建置通過；基本連線與80天／失效案例在桌機、390px與375px兩引擎另10項重驗通過。

GitHub首輪完整瀏覽器930通過，但導頁復原舊案例的成功旗標被另一個index相依檔覆寫。對照#230實際artifact trace，只修共用測試的觀測與頁面就緒條件，新增新版WorldPage請求斷言，並先等懶載入控制台完成再操作頁尾；沒有修改登入、帳號或產品程式。[證據與方法](docs/CI_FOLLOWUP_230_235.md)。原兩檔27項桌機／390px Chromium／WebKit與14項375px兩引擎全部通過，lint／typecheck再次通過；未增加timeout／skip，完整CI對最後head重跑。

本修訂不需新SQL或更換主金鑰。維護者先更新user-settings，再發布Atlas並刷新舊頁；本次皆未執行。正式根因需由維護者部署後依安全診斷核對，不請使用者提供金鑰或原始帳戶回應。

## 指數下載重試、唯讀封存備援與市場隔離（2026-11-05）

Primary self-review only；沒有獨立模型或 Claude 簽核。分支 `codex/index-daily-resilience` 從 main `c3f5c76511` 建立，先以一般 merge 納入 #228，待其合併後再以一般 merge 合入最新 main `afe469f522`（包含 #228 的 `21d49127ee`）。沒有 rebase／force-push；只交付 PR，不合併、不部署、不觸發正式 workflow。

共用 `scripts/index_daily.py` 先批次 Yahoo 下載，只對失敗成員逐檔最多重試2次（5／10秒）。明確 RateLimited／YFRateLimitError／429 使用既有30／60秒退避，持續限流後停止追加 Yahoo 請求。之後唯讀使用已 checkout archive 的 per-symbol index 與年度 CSV，驗 SHA-256、bytes、rows、日期與 canonical 格式。只用 XTAI／XNYS 已收盤 session，價格不作股利還原，不混接來源，不降低原本60／400根及 breadth 同日要求。來源寫入各指數 meta；SOX／SOXX 的價量來源獨立記錄。

警示單市場指數失敗時，另一市場正常更新；相同 params 的失敗市場保留原數值、資料日及計算時間，另標 retained／checkedAt／reason。首次沒有舊內容則 unavailable，沒有替代數值。兩市場指數都失敗時，整份舊 JSON／CSV bytes 不動。retained／unavailable 不追加前瞻紀錄；既有 market-warnings-log.csv 已比對最新 main 完全一致。名單／覆蓋失敗的原有整份保留行為不變。嚴格 Zod 保留舊文件相容性，新增狀態／來源驗證，UI 明示未更新及原因。

本機驗證：npm ci、lint、typecheck、一般 build、Pages build 全通過；Vitest 153檔／1,918項；Python 共用讀取器10項、market warnings25項（含#228）、breadth signals pytest27項、generated真實Git整合35項。桌機／390px Chromium／iPhone WebKit 33項，375px Chromium／WebKit 10項全部通過；最後畫面取景6＋4項亦通過。actionlint 1.7.7 通過。未新增 skip 或放寬斷言／timeout。最終 GitHub CI 結果以 PR checks 為準。

全部來源故障測試離線，沒有向真實 Yahoo 發請求，也沒有重跑正式排程；封存 fixture 由實際 writer 的格式產生，並驗證讀取前後 bytes 相同。實際備援能力仍依已完成封存的日期／根數，資料太舊仍會失敗。封存四位小數與 Yahoo 浮點資料可能略有精度差異，不改研究公式或門檻。更正先前將試算320根誤寫為正式快取上限的說明，未截短快取或改計算。

截圖為合成 fixture 的狀態／來源版面，不是真實行情；以1100px高視窗展示內容，手機寬度維持390／375。已目視檢查 [桌機](docs/screenshots/index-daily-resilience/desktop-retained.png)、[390px WebKit](docs/screenshots/index-daily-resilience/iphone390-retained.png)、[375px WebKit](docs/screenshots/index-daily-resilience/iphone375-retained.png)；同目錄另有 unavailable 截圖。這是 Playwright 模擬，不是實體 iPhone 驗證。沒有修改登入／Supabase／SQL／GCP／永久價格財報／archive 分支，沒有新增通知。

## WebKit 舊版匯入頁面就緒（2026-11-06）

Primary self-review only；沒有獨立簽核。`legacy-import.spec.ts` 的卡片在 ConsolePage 的 Suspense 外先出現；原 CI 在整頁尚未掛載時點擊，版面替換使輸入未落在匯入按鈕。只有新增既有 region「原有均線參數控制台」可見的前置斷言，五處入口共用；原全部步驟／click／斷言逐字保留，10秒 expect／60秒 case timeout 不變。

原始 CI trace／截圖、受控 native pointerdown→LABEL pointerup→MAIN click 的重現，以及修正後同一交錯的成功，見 [LEGACY_IMPORT_WEBKIT.md](docs/LEGACY_IMPORT_WEBKIT.md)。正常前後各20次皆通過，沒有宣稱本機量到失敗率改善；診斷原版1失敗／修正版1通過，兩組證據分開記錄。可重跑腳本只用 fixture 與本機 ConsolePage 回應，不改正常測試輸入。

本機63個帳號隔離／匯入／控制台、14個375px匯入回歸通過。同步main後完整154檔／1,935單元、lint、一般與Pages建置通過。沒有改正式程式、帳號授權、Supabase／SQL、workflow或正式資料。#232已由遠端合併，此附加工作另推PR，不合併或部署。

## WebKit 研究頁面導頁回退（2026-11-06）

Primary self-review only；沒有獨立簽核。從 main `afe469f5229fd66b3515cfa473053dd81480a229` 建立 `codex/webkit-research-smoke`，只推 PR、不合併或部署。

根因為 WebKit 在 `pagehide` 前取消 archive，TypeError 被轉成缺檔回退，導致停止中的文件啟動新 manifest fetch。獨立 Node HTTP + 真實 provider 可重現，排除 Python 預覽回應／Range；完整時序與前後各20次逐次證據見 [RESEARCH_PAGES_WEBKIT.md](docs/RESEARCH_PAGES_WEBKIT.md)。

審查重點：共用下載的 owner 是文件，單一圖表不能取消其他訂閱；listener 覆蓋本文且在 finally 移除；取消不可被年度 allSettled 的部分成功掩蓋；只有取消的 index 拒絕會清除以供重試。beforeunload 不阻止導頁、不新增提示，取消離頁後可重讀，BFCache 舊測試保留。真正的404／503／網路／逾時仍回退。

原 smoke 只加輸出路徑選項，所有旅程、pageerror 收集與斷言完全保留；沒有改既有 unit/e2e spec、伺服器、workflow、Supabase 或正式資料。新真實 HTTP 回歸透過既有 test:research-pages 指令接入 CI。確切檢查計數列於 PR 與 proof；不是實體 iPhone Safari 簽核。

## 市場多頭末期警示與波段計數（2026-11-05）

Primary self-review only；沒有獨立模型或 Claude 簽核。分支從 main `e28a5bed4cb87468f7ae7c71bf7a0ca4a88d0d64` 建立；一個 PR，不合併、不部署、不觸發正式排程。
PR建立期間main已合併#225並更新記錄；以一般merge合入`11d216c89c`，只解REVIEW_PACKAGE的雙方前置段落衝突，兩份內容皆保留，沒有rebase或force-push。相對最新main仍無Supabase／永久資料差異。

新卡片、計算、來源與限制見 [MARKET_WARNINGS.md](docs/MARKET_WARNINGS.md)、[ADR-028](docs/architecture/ADR-028-market-warnings.md)。研究原文保存在 `scripts/market_warnings_evidence.json`，卡片直接讀輸出原文。

審查重點：`swing_cohort.py` 只改首次／更高／合格收盤的計數，沒有更動 ATR 波段偵測、箱型或 EMA。`build_market_warnings.py` 排除未收盤 bar，指數兩個方向各有分母，756日門檻先 shift(1)。領頭羊為每個觀察日 t−1 的名單，窗口 t−(W+4)…t−5，最後五日平均。已知零量與未知量分開；缺少歷史不猜成正常。

CSV 以 (market,asOf) 首次紀錄為準，保存在 main durable records。兩種發布模式都驗證前綴，拒絕改寫、截短、刪除；並行新增做非 force 聯集，同鍵保留先發布者。既有快照一律不動，舊格式明示舊口徑，混合版本不畫比較柱。

本機實測：npm ci、lint、typecheck、一般與 Pages 建置通過；151檔／1,870個 Vitest。完整 Python 執行1,849項、0失敗，1個原有需另啟用的7,000檔封存效能基準未啟用；最後新增的觀察日名單案例另以18個警示專項完整通過。generated真實Git整合35項、breadth pytest24項通過。117個受影響桌機／390px Chromium／iPhone WebKit回歸、45個警示／突破、30個375px兩引擎，以及12＋2個最終版面重驗通過。未新增 skip、放寬斷言或增加測試 timeout。完整 CI 對最後 HEAD 重跑，結果以 PR checks 為準。

未mock Pages 桌機與 iPhone WebKit 冒煙通過，直接比對真實 JSON 兩個比例、avg60、中位數與資料日，保留原財報、SEC、世界資料與月度圖表斷言。首次 PR 預覽只在新檔不存在時放入真實試算的126個交易日切片；它不是網站 runtime fallback，也不會取代既有發布資料。

試算使用先前由 `kline-archive` commit `4c934296a` 唯讀種子重建的320根快取，並非本次最新 Actions cache。指數由 Yahoo 取得七年日線。輸入hash、來源、最新值與十月前後數值見 [proof](../docs/research-verification/market-warnings-proof.json)。CSV 前瞻紀錄沒有拿歷史回算補寫。

限制：320根個股快取無法提供400個有效家數觀測，初次分位數為null；三年日期區間不表示三年都有股票值。研究p值未重新驗證，現行名單有存活者偏差。21日累計／有效股票聯集，與研究每千檔每日不是相同單位；沒有調參追求19%／40%。

截圖為合成數值的版面測試，展示20日切換；初始60日有獨立斷言。見 [桌機](docs/screenshots/market-warnings/desktop.png)、[390px WebKit](docs/screenshots/market-warnings/iphone390.png)、[375px WebKit](docs/screenshots/market-warnings/iphone375.png)。這是 Playwright 模擬，不是實體 iPhone Safari 驗證。

永久行情／財報、archive分支、登入／帳號、Supabase函式／SQL、GCP與原價格監控均未修改。未新增通知。

## 台股 MIS 盤中來源（2026-11-05）

Primary self-review only; no independent sign-off. From latest main `3282e2fa82` (includes #224, #223, #220); merged `b10f5e7dbe` (#222) normally.
只修改 market-chart 的盤中台股來源與必要前端標示；美股、既有歷史、SQL、GCP、登入與永久資料不變。
依使用者提供形狀建立離線假資料，不連線真實證交所；維護者自行部署。
新增按市場代號驗證、40 檔分段、15 秒快取、1 秒節流、2 秒逾時、跨日清空、空價沿用及 MIS-only 今日棒；
Yahoo 與 #224 補洞照舊，失敗完整退回。前端沿用 LiveQuoteFeed，保留 TPEx 歷史來源並顯示 MIS／Yahoo 實際來源。
操作、欄位與部署順序見 [market-chart README](../supabase/functions/market-chart/README.md#台股盤中-mis維護者部署後生效)。
本地 lint／typecheck、152 檔／1,909 單元、Deno check／lint、一般與 Pages 建置通過；合併後 111 個受影響案例與標籤修正後 27 個報價案例通過。
桌機、390px／375px Chromium／WebKit 共 10 張截圖位於 docs/screenshots/twse-mis；375px Chromium／WebKit 40 個與 IPO 就緒五種配置全部通過；完整 CI 最終結果列於 PR。IPO 測試只增加頁面就緒等待，沒有放寬斷言或逾時。自動化不代表實機 iPhone 簽核。

## PR-C：永久封存優先（2026-11-04）

Primary self-review only; no independent sign-off. Branch starts at main `c3668287ae`; review revision merged main `5d2a99b720` without rebase or force-push.
C1～C5 的程式、來源退路、快取與分割基準、可見訂閱、測試及 25 張桌機／手機截圖，見 [PR_C_ARCHIVE_FIRST.md](docs/PR_C_ARCHIVE_FIRST.md) 與 [ADR-026](docs/architecture/ADR-026-archive-first-history.md)。
沒有修改登入／帳號、Supabase 函式／SQL、GCP 或永久行情／財報；archive 分支唯讀。
審查修訂通過 149 檔／1,845 單元、99＋50 瀏覽器、lint／typecheck／一般與 Pages 建置；完整 CI 另跑。
真實 Pages 的文件離開後 fallback race 已補 lifetime／BFCache 測試，原 smoke 以最新資料桌機／WebKit errors0 通過；完整 CI 於修正後 head 重跑。
個股 index／404 使用既有 IndexedDB 按日快取，不下載 manifest；#224 補齊日 K 依交易日比對。#219 全功能保留。
原非選股站點的離線失敗已在未改前端的基準重現：11 個 shell 資源缺懶載入圖表。補 public JS/CSS 預載並保持選股站點不快取策略；不放寬既有離線測試。
實際最終檢查計數記於 PR；目前沒有部署、合併 PR 或執行正式補檔。

## PR-D：交易日曆（2026-11-05）

Primary self-review only; no independent sign-off. Branch starts at latest main `0cb7789772`.
D1 只新增 XTAI／XNYS 的 generated 日曆、既有 LiveQuoteFeed 的交易時段判斷及公開盤前盤後收集的休市 gate。
細節、來源限制與驗證見 [PR_D_MARKET_CALENDAR.md](docs/PR_D_MARKET_CALENDAR.md) 和 [ADR-027](docs/architecture/ADR-027-market-calendar.md)。
原有 15 分鐘一般收盤寬限與日曆失敗的星期／時段退路保留，提前收盤精確停止。
沒有改登入／帳號、Supabase 函式／SQL、GCP 或永久行情，沒有手動執行正式排程、通知、合併或部署。
審查修訂已 merge main 5d2a99b720，獨立 market-calendar.yml 與 vars 開關已完成。143 檔／1,809 單元、建置、78＋36 瀏覽器與 8 Python 通過；完整 CI 另跑。
本地完整檢查與五種桌機／手機配置的結果列於 PR；瀏覽器自動化不代表實機 iPhone 簽核。

## PR-A：報價與圖表介面 (2026-11-04)

Primary self-review only; Claude review remains with the maintainer. Based on main `b0ca518232`.
A1: timestamp restored to the existing list toolbar; one unit and five browser cases pass.
A2: shared regular-session status, with 19 related unit and 30 browser cases passing, plus typecheck. Extended prices never supply the regular trade timestamp.
A3: direct extended quotes, in-flow source details, <=56px list rows. Public Nasdaq responses confirm a missing newly priced issuer; parser and synthetic actual-shape fixtures fixed. Seven Python and 17 related unit tests pass; 50 affected browser executions and 20 numeric-P/E layout cases pass across all five targets.
A4: empty legacy import UI disappears; importable records are offered only in the My footer. Five new unit cases plus 18 related units and 45 browser cases pass. Existing opt-in import, cloud-only data preservation and account isolation assertions remain.
A5: price-alert shortcut commits a canonical horizontal drawing through existing history/cloud sync. Checks cloud grant and successful synchronization, loaded symbol/timeframe and duplicate lines. Five new unit cases (including atlas.save/undo integration) and 20 browser cases pass; all cloud endpoints and notifications are fake in tests. No protected server/auth/SQL/GCP or permanent-record file is edited.
Full lint, typecheck, normal + Pages builds and 142 Vitest files / 1,797 tests pass. The broader affected site suite passes all 141 cases. The existing provider/cache/local-alert/drawing journey passes all 16 cases on desktop and mobile Chromium, iPad and iPhone WebKit. Final source-metadata retention also passes lint/typecheck, 23 focused units and both builds. Original assertions remain, except exact changes required by the requested new status text and removal of the empty legacy prompt; those now assert their new locations/absence explicitly. No skip or timeout was added.
The first full CI site sweep found two phone header-height failures (131.1875px against the unchanged 124px cap), with 836 passes and five pre-existing skips. Explicit compact line heights preserve fonts/content and satisfy the existing cap. The focused five-target run passes 44 cases with one existing desktop skip; the unchanged full CI and downstream offline integrations rerun on the follow-up head.
See `docs/PR_A_UI_QUOTES_ALERTS.md` for exact scope, checks and screenshots.

## Current follow-up: startup, compact watchlists and public market details (2026-11-04)

Primary self-review only; no independent sign-off. Based on latest main `df29c9351`.
The explicit ten-item request is documented in `docs/STARTUP_WATCHLIST_MARKET_DETAILS.md`.
No protected auth/account/Edge Function source, SQL, existing permanent market records or archive branch is edited.
New display snapshots are bounded, read-only consumers of public sources; source dates are never invented.
Verified locally: clean npm ci; lint; typecheck; 137 Vitest files / 1,774 tests;
normal + Pages builds; 5 public market-extras Python tests; 33 generated-branch tests;
36 final browser cases across desktop Chromium, mobile Chromium and iPhone WebKit.
The wider 237-case regression run had 233 passes and four findings (including a fractional
43.999996px touch-target measurement). The accessibility label, WebKit padding and 45px
compact-control fixes are verified without weakening
assertions (80% main viewport, 44px controls, <=52px rows). Existing auth, holdings, import,
navigation, live quotes, PWA and stock-view cases in that wider run passed.
Real-source smoke in an external temporary directory obtained AAPL's after-hours trade timestamp
and an honestly unavailable premarket observation; no permanent records were written.
Final semantic review also separated Nasdaq expectedPriceDate/pricedDate from listing dates; the five Python cases, 14 focused unit cases and 12 stock/IPO browser cases passed again.
Final boundary fixes keep hyphenated share classes (BRK-B) eligible for same-time volume, and preserve a known startup failure after the 15-second waiting timer. Their unit/browser assertions are included without relaxing the gates.
The first complete CI browser gate (804 cases) reported 786 passes, five existing skips and
13 findings: old caption/footer/theme/error assertions plus one premature WebKit quote-menu
interaction. Tests now assert the new exact footer locations, storage-to-health adjacency,
compact picker/chart alignment, distinct missing/invalid reasons and a settled NVDA chart.
The affected 78-case suite passed 77 with its existing desktop-only skip. No assertion was
removed or broadly relaxed; no new skip was introduced.
Optional extended quote fields also tolerate null/zero/malformed metadata without rejecting otherwise valid regular bars; the complete 1,774-unit suite, lint and both builds passed after this compatibility fix.
CI will verify the exact pushed head. No merge or deployment is authorized.

## Current follow-up: timeframe fixation, calibrated breadth and list evidence (2026-11-02)

Primary self-review only; no independent sign-off. Based on main `133220a01`.
On November 4, integrated main `04feb00d2` into this feature branch to resolve the three
workflow/review/CSS conflicts. Both sets of styles and review entries remain. Current selector
ranking, 2-year scores, selector v2, live price updates and update timestamps are preserved;
their implementation remains identical to main outside the existing recommendation wrapper.
The previous feature head `167ab294a` passed all four CI workflows, including the complete site,
disposable PostgreSQL and offline integrations. The merged head is verified again separately.
After integration, lint/typecheck and both builds passed; all 1,759 tests in 135 Vitest files
passed with one worker. An initial concurrent-build run exceeded the unchanged 5-second SEC
lineage test limit; rerunning without the competing builds passed, with no test or timeout edit.
All 84 related desktop/mobile Chromium and iPhone WebKit cases passed, including selector v2 and
live quote refresh/update timestamps. Live quote coverage is also included in the PR CI sweep.
The diff against current main contains no auth/backend or permanent market-record changes.
The two implementation subtasks followed the model allocation in the user's attachment;
their implementation checks are not represented as independent review.

Existing v4 symbol/timeframe ownership and storage authorization remain. The indicator panel
and recommendation popover expose the current timeframe's existing MAs and drawing locks.
Batch fixation goes through AppStore's guarded indicator and drawing APIs, preserves anchors,
and excludes Volume, foreign timeframes and other symbols. Daily stock/monitor parameters remain
separate, under an explicit daily disclosure on non-daily charts. The popover's editor mounts
only while open; existing recommendation fetching and apply/cancel/fix behavior remain.

The attachment's Python rules/core are unchanged; imports, workflow wiring, and input-quality
checks are integrated separately. Quarterly/manual calibration and daily updates share the
universe publication owner and concurrency group. A bounded, fail-soft signal step installs
its own optional dependency, so errors cannot consume the whole job or block original breadth
publication. Missing, short, empty or stale index histories and excessive overlap fail before
writing. No price, financial or archive record is modified. Bootstrap stores only newly derived
aggregate history and calibration, with provenance in scripts/breadth_signals/README.md.

Real calibration requested all 5,346 website-listed US symbols, all with nonempty history.
The 5,937-day breadth sample is 2003-03-28–2026-10-30; five indices have 57–67 completed trades.
S&P 500 hit rate is 68.25% versus the same-rule arbitrary-day 47.61% baseline. Untouched generated
breadth overlaps 120 sessions with maximum MA20/60 differences of 0.4 percentage points each.
Actual sample dates and the higher Russell/SOX results relative to the attachment are disclosed
without changing rules. The real daily payload also passes the frontend contract with all five
indices. Physical trading performance and independently reproduced TW research are not claimed.

Optional breadth parsing isolates malformed indices and rejects invalid top-level data. Stale
signal dates do not label newer breadth. Numeric breadth, source/date, chart and TW segments
survive missing/invalid signals. Visible P10/P90 bounds, five percentile zones, index plans,
selectable historical markers and folded evidence use the existing SVG chart and theme variables.
TW has no calibrated trading labels; overbought is not presented as a sell instruction.

Watchlist explanations reuse the existing evaluator over each isolated condition and its complete
source, preserving fixed-MA precedence, strict/inclusive boundaries, repeated growth gates and
missing-data policy. Prior membership is not treated as historical indicator evidence. Explanations
stay in UI memory; saved definitions, collector history, last-opening baseline and cloud payloads
are unchanged. Source removal, manual removal and unavailable inputs have distinct explanations.

Clean npm ci, lint, typecheck, normal/Pages builds and the disabled-sync collector command passed.
All 1,743 unit tests in 134 files passed; the final changed-component subset passed 20 tests.
Python: 24 attachment/fail-soft tests and 63 breadth/generated-publication regressions passed.
Failure fixtures use complete calibration and assert the specific rejection reason; a successful
daily run also appends the new site session, emits all five indices and leaves source breadth intact.
Related desktop/mobile Chromium and iPhone WebKit site regressions passed all 114 cases in 8.1
minutes. Screenshots were visually inspected for chart-local controls, current evidence
and calibrated breadth; browser automation is not physical iPhone verification.
The original chart gesture/timeframe suite additionally passed 23 cases, with its existing
desktop-only touch skip, across desktop/mobile Chromium and iPhone WebKit. The Python CI matrix
now explicitly installs pytest and runs the attachment tests in both records-only and generated
modes; unittest discovery alone does not execute pytest-style function tests.
The full CI site sweep passed 754 cases and exposed three profile variants of an old volatility
test expecting daily recommendations immediately on a weekly chart. Its interaction now expands
the explicit daily disclosure before retaining the original visibility/value assertions, matching
the weekly recommendation test. No assertion was loosened or production code changed for that fix.
The four-file follow-up (volatility, recommendation, stock views and layout) passed all 30 cases
across desktop/mobile Chromium and iPhone WebKit; targeted lint also passed.

Protected auth/account/backend files, outer navigation, permanent K-line/price/financial records,
archive branch, SQL, notifications and deployments are untouched. No merge or deployment.

## Previous review: ma-selector ranking, 2-year score and selector v2 in the recommendation panel (2026-10-30)

ma-selector PR #9 added three display-only features to its web page: stock-level ranking against the 83 reference stocks, a 2-year reference score on short/medium candidates, and the experimental selector v2. The companion ma-selector branch `claude/atlas-v2-fields` writes them into the recommendation JSON (VERSION 2; production fields byte-for-byte unchanged, extras omitted without their reference files). Atlas parses each extra as optional — a malformed extra is dropped, VERSION 1 files still read — and shows: 「贏過 X%」 under each range, 「2年 NN」 on short/medium candidate buttons, and a collapsed 「實驗選線 v2（尚未驗證）」 section with toggleable candidates, suitability with ranking, and 「套用 v2 全部」 (adds only missing daily SMAs by id, as the current apply does). The current picks, fixed-parameter flow and toggles are unchanged.

Local verification: typecheck, lint, production and Pages builds passed; Vitest 128 files / 1,697 tests passed (3 new, using fixtures generated by ma-selector's own `recommend()` on synthetic prices). Playwright desktop and phone Chromium for `ma-recommendation.spec.ts`: 8 passed (2 new: ranking, 2-year scores, v2 apply/toggle; v2 without a second line). The phone range-label column was set to `nowrap` after a screenshot showed per-character wrapping. WebKit runs in CI only. No physical-device or independent review sign-off is claimed.

## Previous follow-up: Chinese heatmap, asset lists and P/E (2026-10-31)

Primary self-review only; no independent sign-off. Based on main `e60f63d8a`.

The US heatmap translates display labels only (152 current Nasdaq names plus common aliases),
leaving source IDs, grouping, weights and returns intact. Compact labels retain full tooltip/aria
names. The shared permission display now precedes data health at the foot of every page, while
login/auth code and storage policy remain unchanged. Screener virtualization keeps its existing
behavior within a near-viewport-height list.

World assets default to quote rows, with an explicit continuous-gallery toggle and the existing
complete chart workbench. The read-only provider validates source identity and quote/candle
alignment and never substitutes stocks on failure. Existing research drawing identities are
reused for account/symbol/timeframe ownership and saved MAs. BTC source/calendar guards remain.

The stock P/E time series below the full-height K-line uses the existing historical EPS rules,
publication dates, split basis and weekly prices. Unsupported or missing data fails locally;
no current-EPS retroactive history is fabricated. The footer and P/E are accessible by scrolling,
without reducing the plot's initial height. Changing stock returns the main scroller to the top.

Clean npm ci, lint, typecheck, normal build and Pages build completed. All 1,708 unit tests passed.
Desktop/mobile Chromium and iPhone WebKit new-feature checks passed (15/15). A broad existing-site
sweep ran 411 cases; it exposed duplicated Taiwan aria names, shortened stock header symbols and a
12px safe-area sizing error, all now fixed in production code. The final seven-file rerun passed
98 cases with 4 device-specific skips, including every previously failing case, legacy research
drawings, BTC source rejection, chart ownership, navigation and portrait/landscape safe areas.
Other existing financials, watchlist, screener and account-isolation cases passed in the broad sweep.
The PR checks run the full site suite, real Pages source checks and existing offline storage gates.

CI also exposed the collector's old import of the browser data facade: the added provider made
esbuild reach Vite's raw BTC CSV import. Valuation helpers are moved byte-for-byte into a shared
fundamentals module, with the public facade re-exported. The collector and pure filters now import
that module directly. The actual collector bundles/runs with synchronization disabled, and a new
esbuild regression test proves browser providers/raw assets stay outside its dependency graph.
After that extraction, the complete 130-file unit suite, both builds, lint/typecheck, the real
disabled-sync collector command and 36 additional desktop/mobile/WebKit P/E and screener cases passed.

No permanent market files, authentication implementation, Supabase functions, SQL or deployment
configuration changed. No merge or deployment is performed. Physical iPhone testing remains a
maintainer check; automated WebKit is not claimed as physical-device verification.

## Previous follow-up: full-market breadth and chart review (2026-10-30)

Primary self-review only; no independent sign-off. Based on main `5910a85e0`.
Production breadth now reads the existing full-market listing/cache reader and
uses the same listing age/size and 90% coverage gates as entry-success rates.
MA20/60 math and legacy analysis CLI remain. Entry-success calculations are
unchanged. Coverage failures retain the prior output, and daily no longer owns
or overwrites the breadth output; only universe publishes it to generated.
No price/cache/archive inputs are written by the new collector.

Global labels and rate headline widths are adjusted without changing yield,
policy-bound or reasonable-band calculations. An explicit single minmax(0,1fr)
rate-card grid track prevents old canvas dimensions from becoming a minimum
width after a desktop-to-phone resize. This keeps the no-overflow assertion.

StockTabs can host the existing recommendation and volatility floating menus.
Scoped selectors exclude all popup form buttons; the compact original header
height, chart lifecycle, candidate apply/cancel and original grouped-parameter
editing stay intact. Screener review reuses StockChartList after the existing
filter/search/sort pipeline, including saved-MA precedence, six-month range,
lazy paging and offscreen chart disposal. It never evaluates/saves a watchlist.

The research headline uses only the published full-market rsRank, displaying
its original date/benchmark independently of the comparison controls; absent
rankings are not estimated. Existing cumulative-return comparison remains.
Theme charts opt into the existing ChartEngine histogram and real symbol volume
formatting. Daily/weekly/monthly bars still come from the existing provider and
aggregator; other DrawableCandleChart callers retain their original default.

Local checks include clean npm ci; 1,696 tests in 128 Vitest files; 97 Python
breadth/full-market/closed-session/generated-publication tests. Lint/typecheck
and normal/Pages builds pass. Final related site subset: 71 passed / 1 existing
skip; normal drawing/timeframe regressions: 21 passed. The broader site checks
also cover all new chart/RS/volume flows; initial layout failures were fixed
without loosening their bounds and verified by the final subset. Browser
coverage includes desktop, mobile Chromium and iPhone WebKit with mocks, not a
physical-device or live-price claim. Python outputs/journal tests use temporary
files. The Actions real-cache breadth check writes only to /tmp and never saves
cache or publishes outputs.

Protected auth/account/server files, outer site navigation, permanent price,
financial and K-line records, archive branch, SQL and notifications are untouched.
No merge or deployment.

CI navigation follow-up: the WebKit trace showed a metadata heading followed
by reload before the lazy FX candle effect started; fetch then ran on an
unloading document. The research reload/back regression now requires validated
OHLC before each navigation (and checks commodity OHLC too). Its strict empty
page-error assertion is unchanged; no error filtering, timeout increase, retry
configuration or production fetch behavior was changed.

## Current follow-up: bond layout, temporary screener conditions and drawing editor (2026-10-30)

Primary self-review only; no independent sign-off. Based on main `3334513d5`.
JP and US share the three-number headline component and summary/band/spread
ordering. The BOJ point target is displayed as a point, with its nature disclosed;
no bounds or missing history changes are fabricated. The five global views use
short labels and a five-column phone row with 44px targets. US scenarios and ETFs,
all routes, data loaders, models and sources remain unchanged.

Temporary screener filters now come only from the explicit URL. Group/market
switches clear conditions and close the old draft. Fresh visits no longer restore
old per-market values. Explicit shared/back/reload URLs and saved watchlist rules
still work; existing preference data and import/export helpers are retained.
There is no timer clearing a user's ongoing work.

The stock drawing dialog focuses Cancel before the native color field. A
successful settings commit closes the quick editor through an optional callback;
validation errors remain visible. Non-quick panels and the shared/account dialog
are unchanged. Canonical anchors, gestures, lock guards and storage schema/queues
are unchanged. No auth/account, protected server, shell-navigation, permanent
price/financial/K-line, SQL, notification or deployment changes.

Actual local validation: clean npm ci, lint/typecheck, 1,694 Vitest tests in 128
files, normal and Pages builds; final 60 site-browser and 21 normal drawing/
timeframe tests passed across desktop/mobile Chromium and iPhone WebKit. A wider
site run passed 158 cases with one existing desktop skip, and exposed six copies
of the former P/E auto-restore expectation. These now require a fresh visit to
clear filters and an explicit URL to restore them; the final run includes all 15
P/E tests passing. Original validation, sharing and saved-strategy gates remain.
The updated 320/375/390px five-view layout regression is included in CI.

See [behavior and verification](docs/BOND_FILTER_EDITOR_FOLLOWUPS.md).
Headless WebKit is not physical-iPhone certification. No merge or deployment.

---

## Previous follow-up: market sections, US/JP yield bands and drawing menu (2026-10-29)

Primary self-review only; no independent sign-off. Based on main `8d360e149`.
Market content navigation combines TW/US/JP/KR/EU under 大盤 while retaining each
country selector, route compatibility and last-country memory. 全球 and 題材 stay
separate. No application-shell or bottom-navigation changes.

Japan's new global view shows 10Y−BOJ spread/history and the requested reference
band, without ETFs or scenarios. US adds the same band while keeping its previous
content. The supplied coefficient snapshot and JS formula are versioned; Python
OLS uses residual n−2 and spread sample n−1, completed months only, full history,
and per-country failure isolation. Recent BOJ effective dates were checked against
official statements, with the older attachment dates disclosed. Original models
and dates survive unavailable, truncated or unreleased monthly source data.

The existing daily/rates workflows produce only two new generated reports, with
their existing owner/concurrency protections. No new writer or external API in
the browser. Read failures show a dated attachment baseline, never a fresh quote
or fabricated history. A live read-only collector check returned official JP
2026-10-28 10Y=2.867%, BOJ=1.25%, spread=1.617pp, with no missing MOF source.
It wrote review output outside the repo, not permanent records or hosted reports.

New drawings use 2px unless a custom default exists. Existing styles/ATR, canonical
anchors, commit-on-release, lock/pan ownership, history and storage remain. Only
selection/release emits a transient host-local point for a clamped DOM menu;
pointer movement does not update React or persist pixels. Menu coordinates include
the legend's offset and prefer outside the projected shape to leave its other
handles/body reachable. Lock/delete/settings/deselect have 44px targets, settings
reuse the editor, and mobile no longer consumes a bottom row. Gesture instructions
also float inside the plot, keeping its height stable before/during/after drawing.

Actual local checks: clean npm ci; lint/typecheck; full Vitest 1,694 tests
in 128 files; 12 new Python tests plus 49 existing rates and 33 generated-storage
tests; normal/Pages builds; 122 site-browser checks passed with one existing
desktop skip for a phone-only sheet. Final code passed 56 normal drawing/gesture/
storage/timeframe tests (one original desktop skip for mobile touch), and 44 site
tests (one original desktop skip for a phone-only sheet), across all three profiles.
These retain corner/body edits, locked native pan, undo/redo, symbol/timeframe
ownership, V3 import/V4 export and ATR coverage. New tests assert 2px, the menu's
pixel position/44px targets, unchanged plot height before/during/after placement,
and lock/edit/delete. No gesture assertions or test timeouts were weakened.
The cold lazy-navigation/old-deployment recovery helper now selects 大盤, with
both original recovery scenarios passing on all three profiles (six tests).
Full Python CI exposed an existing synthetic full-market size fixture that
explicitly omitted 2026Q3, while the real 2330 file now contains that quarter.
Newer Yahoo data correctly beat that older official fixture. Only the synthetic
coverage is completed; source precedence and all source/size assertions remain.
All 40 growth tests pass; no production financial implementation or record changes.

No dependency/lockfile, account/auth, protected server-function, permanent price,
financial or K-line archive changes. No SQL, notifications, deployment or merge.
Headless Chromium/WebKit is not physical-iPhone verification. Details and sources:
[MARKET_BONDS_DRAWING_CONTROLS](docs/MARKET_BONDS_DRAWING_CONTROLS.md),
[ADR-023](docs/architecture/ADR-023-market-bonds-and-drawing-menu.md).

---

## Previous follow-up: preserve the original stock MA source (2026-10-29)

Primary self-review only; no independent sign-off. Based on main `b77a4a141`.
The previous dialog only read/wrote the dormant ungrouped row while the chart
never hydrated stocks settings; the monitor gave that new row priority over
original grouped values. All consumers now resolve original grouped stock rows
before dormant duplicates, with the lowest grouped ID as a deterministic
fallback for legacy aliases. No membership or notification consent is added.

Fixed editing opens the original saved values first and explicitly offers the
currently applied chart values as a replacement. The original ID/ticker/group
are retained on confirmation. Disclosed dormant duplicates are deleted only
after the primary save succeeds; partial cleanup reports an error and retries
start with a fresh read. Changed/missing originals and account-context switches
stop follow-up writes. This uses the existing owner-scoped API; no SQL, protected
server functions or account/auth implementation is changed or deployed.

Chart hydration adds daily SMA instances with stable source IDs and 2px width;
manual/locked indicators, other timeframes, drawings and view state are preserved.
An unchanged source fingerprint does not override interactive toggles. Previews
are read-only and prefer saved stock values to selected-list MAs; their initial
and reset range is six calendar months from the last actual bar, with full
history retained for warmup/zoom. The watchlist-only index strip is removed.

Validation evidence and operational limits are recorded in
[STOCK_PARAMETER_CONSISTENCY](docs/STOCK_PARAMETER_CONSISTENCY.md). Browser tests
exercise the real chart canvas, grouped/dormant persistence, cancellation,
failed writes/loads, independent stock MAs and six-month zoom/reset. Existing
account privacy, console, navigation, signal, market, drawing/timeframe and
indicator behaviors remain regression gates. Headless WebKit is not a physical
iPhone verification. Production records are unchanged until a user confirms an
edit in a maintainer-published build.

Actual local results: clean npm ci, lint/typecheck, normal/Pages builds;
1,686 Vitest tests in 127 files; 61 relevant Python tests; 180 site-browser
regressions, followed by final 39-case canvas/import and 21-case import reruns,
all passing across desktop/mobile Chromium and iPhone WebKit. The normal
1D/1W/1M scope test passed all three platforms: one initial WebKit global
45-second timeout under concurrent browser work was rerun alone unchanged and
passed in 19.2 seconds. No assertions or timeouts were weakened. Original
account/auth and protected Edge Function paths, lockfile and permanent market
records are untouched. Legacy import retains the account's values and now
avoids reintroducing grouped/dormant duplicates for normalized ticker aliases.

---

## Current follow-up: price-axis isolation and watchlist chart review (2026-10-29)

Primary self-review only; no independent sign-off. Based on main `3cece7a70`.
Native price-axis dragging disables autoscale on the reused candle series. A
real-canvas browser reproduction switched synthetic 20-price AAPL to 2,000-price
NVDA: the old engine showed correct OHLC but zero candle-colored pixels. Public
price-scale applyOptions re-enables autoscale on symbol/timeframe changes and
explicit Reset View. Same-context refresh, saved logical ranges, canonical
drawings and per-timeframe indicators are retained.

My Lists selects the default existing list and exposes a controlled selector
immediately below the source tabs. ConsolePage continues to own definitions,
evaluation, history and synchronization. The old lower selector is moved; recent
search is removed only from this board, with global search/history preserved.
The chart-review button uses every current row, automatic 20-row batches,
offscreen chart disposal and native vertical/wheel scrolling. MiniChart/provider
are reused without preset stock MAs or new persistence.

The four stock tabs now share compact styling between the workspace and financials.
Financial identity comes first, period/display controls remain, and folded secondary
queries sit in the tools row. The original 112px mobile header budget and scrolling
header tests remain unchanged and pass. No account/auth, Supabase, navigation-shell
or permanent market-data files are changed; existing MEXC and monitor behavior remains.

Actual local validation: clean npm ci; lint/typecheck; 1,677 unit tests in 126 files;
normal and Pages builds; 209 affected desktop/mobile Chromium/iPhone WebKit site
tests passed with one original desktop skip for a phone-only sheet; three normal
browser timeframe/drawing reload/export tests and three global-search/history
checks passed. New tests compare rendered candles, top selector order/defaults,
60-row chart review and the shared stock-tab measurements. Older list tests now
assert option counts and dropdown selection while retaining their functional gates.

No new dependencies, SQL, server deployment, notifications or merge. Synthetic
prices and fake services only; headless WebKit is not physical-iPhone certification.
See [the implementation notes](docs/CHART_WATCHLIST_FOLLOWUPS.md) and
[ADR-022](docs/architecture/ADR-022-price-scale-and-watchlist-review.md).

## Previous extension: Discord monitor signal groups and screener health layout (2026-10-28)

Primary self-review only; no independent sign-off. Based on main `7dfa54650dee5b476f1d54da8ec337cf49b5271c`.
The watchlist board keeps its current default and adds 突破／跌破 beside LINE 熱門.
Group details coalesce triggered MAs per stock, show daily candles/volume with existing
MiniChart, preserve vertical/wheel page scrolling and button/pinch zoom, automatically
load further cards and release offscreen canvases. Existing chart wheel behavior stays
the default elsewhere. Back navigation restores the group heading's focus and position.

The independent `monitor-signals` function reads only the verified cloud owner's
existing last-successful Discord state. None/device are denied server-side before
private reads. Shared identity/grant helpers are reused, not changed; user-settings,
chart-drawings, login/account files, app shell and monitor producers are untouched.
Pagination has an explicit cap, output uses a field allowlist/no-store, account changes
cancel old requests, and personal results stay in RAM. Body size and upstream lifetime
are bounded. The page shows only each market's latest signal session (exchange-local
date) from a 30-day last-state read, not full notification history.

The screener container now grows with its content while the virtual list remains a
bounded scroll region. Synthetic 390×520 comparison reproduced 214px of overlap in
the old CSS; the fixed layout has a 34px gap. Browser assertions check geometry,
virtual scrolling, disclosure access and the final health row within main.

Actual local gates: clean npm ci, lint, typecheck, 1,636 unit tests across 125 files,
normal/Pages builds, and 156 broad desktop/mobile Chromium/iPhone WebKit regressions
passed. Twenty new unit cases include actual Edge entrypoint execution with fake
LINE/database responses, ownership/grants, malformed inputs, paging/truncation,
revocation and context races. The final shared-chart/scroll/focus run passed 53 cases;
its WebKit long-list case passed after correcting the test to address the price-pane
canvas and using supported DOM touch events (54 cases covered). The negative control
requires horizontal drag to be handled while vertical touch remains uncancelled.
Preview bundles do not contain the server-role environment key name.

No production data was queried, no SQL executed, no notification sent, no deployment
or merge performed. New function enablement is a maintainer action; missing service
shows an error/retry without changing saved lists. Headless WebKit is not a physical
iPhone sign-off. See [the runbook](../docs/ATLAS_MONITOR_SIGNALS.md) and
[ADR-021](docs/architecture/ADR-021-monitor-signals-read-only.md).

## Previous feature: MEXC read-only synchronization, PR B (2026-10-28)

Primary self-review only; no independent sign-off. Started from main 61eb973 after
#199 merged. Cloud users can enter a MEXC key pair on the website. The server checks
the official key permission endpoint, accepts only known read scopes, and performs
three fixed-origin GET requests. It never trades, transfers or withdraws. All tests
use fictitious keys and a fake MEXC transport; no real MEXC API call was made.

AES-GCM encrypts BOTH credentials with a server-only 32-byte environment key and
owner/account/version AAD. Only last-four metadata and sanitized balances/quotes
return to the browser. Payloads are bound to their storage context BEFORE awaiting
identity initialization, preventing a key or holding write from moving to a newly
selected account. No auth files are changed. Private tables/RPC remain service-only.

Server rate limits, post-I/O grant checks, shared owner locks and one-use claims
prevent rapid retries, revoked writes, stale-cost replacement and resurrection
after disconnect. Unknown/new/increased costs remain staged, not zero-cost profit.
Confirmed averages survive decreases; quotes stay per account. No daily P&L is
invented from rolling 24h values. Visible-page five-minute polling pauses during
review, editing and hidden pages. Existing manual imports and navigation remain.

Validation before PR: clean npm ci; lint and typecheck; 1,656 Vitest tests / 124 files; both builds; 150 affected browser regressions, followed by 63 storage/holdings/MEXC checks and 24 final MEXC checks across desktop Chromium, mobile Chromium and iPhone WebKit. Static SQL parsing passes. Frontend bundles contain no server master-key lookup or MEXC upstream client header.

New SQL was statically parsed with pglast, not executed. Relational-fake tests execute
the actual handler/crypto, not actual PostgreSQL RLS/locking. Maintainers must verify
and manually apply SQL, configure HOLDINGS_ENCRYPTION_KEY, deploy user-settings, then
publish the frontend. See [the runbook](../docs/ATLAS_MEXC_SYNC.md). No deploy or merge.

## Previous feature: holdings import and P&L, PR A (2026-10-28)

Primary self-review only; no independent sign-off. The 自選 console retains its
default list view and gains 清單 / 持股. Browser-only CSV/XLSX/paste parsing feeds an
editable preview and account snapshot replacement, with saved column-index mappings
and explicit missing-cost / non-trade / incomplete-history review. All fixture values
are fictional. The legacy official KGI inventory image has no cost column; tests
therefore require correction instead of inventing an export cost. Firstrade transaction
files reconstruct average cost, including partial/full sales and net purchase fees.

Quantities and costs are decimal strings, prices use existing providers, and missing
quotes/FX remain explicit partial totals. USDT is never silently treated as USD.
Known ETF flags come from the official catalog. Mobile controls retain 44 px targets.

Storage follows the existing verified context: guest RAM, device account-qualified
userStorage, cloud Supabase plus RAM only. Account changes invalidate old operations
and unmount raw imports. Normalized positions alone use fixed-URL POST, no-store
responses and sanitized errors; raw files, extra columns, positions in URLs/logs or
analytics, fallback local cloud saves, notifications and broker connections are absent.

Every holdings server action follows requireCloudStorage; verified owner is bound
inside a service-role-only RPC. SQL declares RLS, explicit privilege revocation,
owner predicates, transactional account replacement, per-owner serialization, row
caps and revision checks. Per the user's instruction NO SQL was executed; handler
tests use the existing relational-fake style and do not certify PostgreSQL locking
or RLS. Maintainers must review/apply SQL and verify permissions, then deploy the
function, then release the frontend. See [the runbook](../docs/ATLAS_HOLDINGS.md).

The branch was rebased onto main `13c1ab5d58db209f1506fdd75cede34ac62e3e67` after #197 merged; both data status and its comparison features remain intact. Clean npm ci, lint, typecheck, 1,616 unit tests / 123 files, both builds and 147 targeted desktop/mobile/WebKit integration tests passed before opening the PR. An additional 27 holdings browser checks passed after adding preview action guards (finish or cancel before switching/reloading account actions).

No merge, deployment, permanent-price/history modification or MEXC call. PR B starts
only after A is merged. Actual clean-install/build/unit/browser checks are recorded
in the PR; headless WebKit is not a physical iPhone or real-broker-file certification.

## Previous extension: 資料狀態與三項公開資料比較（2026-10-28）

由最新 main `fe7b39f50348b55241056ccd373b4feab2530a04` 開分支。

- 新增「我的 → 資料狀態」，18 個來源與八個 workflow，前端僅讀約 10 KB 的 `data-status.json`；來源政策集中在 Python `SOURCES`。交易所日曆包含 TW／US 休市、早收盤、夏令時間與收盤後發布寬限。
- 圖表研究新增個股與大盤價格報酬比較；選股新增兩日同條件名單進出；題材頁新增產業同期間報酬、上漲比例與完整共同樣本量比。
- 新增 generated-only producer、owner 與忽略路徑。沿用既有 owner delta／非 force 重試；讀取 archive manifest 與還原的 rolling cache，無永久來源寫入。選股歷史快照首次寫入後不覆寫，每個市場只保留最近 10 個資料日（衍生輸出，不列入 append_only），索引可更新。
- 原始功能只加入四個入口。登入／帳號指定路徑、Supabase functions、網站外框、永久價格／財務檔、archive 分支均沒有修改；無通知、合併或部署。

驗證：`npm ci`；1,550 項 Vitest／119 檔；lint、typecheck、正常 build、Pages build；Python 16 項新分析測試與 33 項 generated storage 測試。以實際 generated 文件與 archive manifest 唯讀解析，18 來源皆有有效日期，八個 workflow API 皆取得紀錄。新增 status owner 的真實 disposable Git 測試證明 concurrent daily 更新保留、main 永久記錄不動、舊快照不可覆寫。完整瀏覽器回歸 179 通過／4 項既有平台略過；追加歷史價格口徑保護後，受影響的資料狀態、比較、選股條件與本益比 57 項全部通過。

已接受限制：歷史名單從功能上線後開始保存，需兩個資料日，不倒填財務；固定均線採目前設定對齊歷史行情，要求收盤與快照同價格口徑，不一致或參考缺少時停止比較。狀態監控已發布衍生檔，不直接輪詢原始 TWSE 等端點；季度擷取時間不是財報期別，date-only 不捏造時分。archive 日期為市場最大值。產業成員採目前分類、具有存續偏差；缺快取的量能顯示未知，不等於零。實體 iPhone 操作未驗證；沒有獨立外部審查簽核。

詳細門檻與口徑：[資料狀態與比較功能](docs/DATA_STATUS_AND_COMPARISONS.md)、[ADR-018](docs/architecture/ADR-018-data-status-and-public-comparisons.md)。

## Previous follow-up: iOS top-level LINE app launch (2026-10-27)

Real-iPhone report on #185: the hidden `line://app` iframe never opened LINE from the
home-screen PWA (iOS WebKit ignores custom schemes in subframes). iOS/iPadOS now
activate a disposable `line://app/{LIFF_ID}?intent&write` link (top-level) inside the
same synchronous gesture; only `line://app/` may be navigated, never http(s), no
reload or window.open. Android keeps the subframe: LINE documents no `intent://` form
and a top-level failure could replace the receiver. If the page is still visible and
focused ~1.5 s later (no hidden/blur/pagehide), the existing manual link becomes a
prominent button with a hint; nothing is auto-opened. Proof scope, reverse code,
network binding, TTL, one-use claim and server grants are unchanged. Browser tests
stub the scheme click and assert no main-frame navigation/pagehide. No server change.

## Previous follow-up: iOS launch sheet and receiver focus (2026-10-27)

Primary self-review; no independent sign-off. #184 was already merged, so this is
a separate PR from current main. Mobile user gestures dispatch a legacy line://app
URI in a disposable child frame, never navigating the RAM-only receiver or opening
a window first. LINE's official deprecation and takeover warning are explicit in
[the runbook](../docs/LINE_LOGIN_LAUNCH.md); this is not described as a newly supported
secure app-link scheme or as headless proof of iPhone native dispatch. Existing
reverse code, network binding, read/write proofs and server grants remain mandatory.

Fallbacks load a real static-first HTML entry before offering the official HTTPS
LIFF link; close failures leave readable X instructions. The helper gets its LIFF
ID from the build, ignores query-selected IDs/redirects, strips its own query, uses
no-referrer and never polls, initializes SDK or writes storage. Original pending
receivers scroll/focus the code field on foreground and on late readiness.
Tests model OS dispatch without claiming a real app launch; they cover no primary
popup/navigation, frame cleanup, wrong code/network regressions, focus, blocked
close, no-JS explanation and malicious target rejection. No SQL, Edge Function,
production settings, merge or deployment. Actual test counts are in the PR.

## Previous follow-up: reverse confirmation and same-network binding (2026-10-27)

Accepted the reported approval-phishing gap: a visual pairing warning alone cannot
stop a receiver who convinces a visitor to approve its link. The original receiver
must now manually enter a separate six-digit code shown only after verified LINE
completion. Server randomness uses unbiased rejection sampling; the row stores only
a secret-salted, domain/intent-bound hash. Empty readiness polls neither reveal the
code/identity nor consume attempts. SQL row locking counts wrong codes and deletes
on the fifth; cancellation returns no ciphertext. Existing read/write proofs, visual
pairing code, TTL, encryption and final account/grant confirmation remain required.

Begin and complete bind an independently domain-salted IPv4 /24 or IPv6 /64 hash.
Only CF-Connecting-IP from the current hosted Supabase ingress is accepted. No
X-Forwarded-For / X-Real-IP fallback; malformed/missing values and Cloudflare's shared
cross-zone Worker sentinel fail closed. Read-only GET probes confirmed this actual
endpoint rejects a forged CF header while a forged XFF survives; function ingress
logs were queried only for booleans, never client IPs/tokens. Primary official-source
references, evidence table, scope and network routing limitations are in
[the handoff runbook](../docs/LINE_LOGIN_HANDOFF.md). Shared NAT/VPN membership does
not prove identity; neither control is claimed to stop disclosure of the reverse
code to a phisher. LINE approval explicitly says only to approve a login just
initiated on one's own device.

The manual SQL supports old schema upgrades and repeated application. New columns
are nullable for legacy rows, which fail closed and must restart; the six-argument
RPC overload is removed. Permissions stay RLS/private/service-only SECURITY INVOKER.
No production schema/function/frontend deployment, merge, grant or personal data
change was performed. SQL -> function -> frontend remains a required rollout order.

Native disposable PostgreSQL covers concurrent wrong guesses, limit/deletion,
legacy rows/overload removal, missing/different networks and one-use consumption.
Browser regressions execute the real shared handler and cryptography with simulated
trusted ingress, plus the pinned real SDK in separate storage partitions. They cover
same-device flow, correction of a wrong code, five guesses and network rejection.
Actual test counts and exact-head CI are recorded in the PR. Primary review only;
no external independent sign-off or physical iPhone/real LINE consent claim.

## Previous follow-up: real SDK storage partitions and one-time LINE handoff (2026-10-26)

The official SDK 2.31.2 reproduced the reported loop: its own partition exchanges
the callback code, while a new browser context with the same callback has no PKCE
verifier and remains logged out. Earlier account-return doubles did not model
that behavior. The deployed root also redirected before primary SDK init.

Mobile / standalone login now uses a separate LIFF window and a two-minute
one-use handoff. Receiver and sender proofs are separate; only hashes are stored.
The sending page requires an explicit top-level approval and matching visual
pairing code before transferring anything; merely visiting a link does not
complete a handoff, and framed approval is rejected. The visual code is not an
authorization key. The verified ID token is AES-GCM encrypted with a server-only key and bound to
its intent. The receiver confirms the account and still needs the normal fresh
access.get grant. No URL or candidate identity can grant persistence. Private
RLS storage, service-only invoker RPC, bounded capacity, expiry and atomic
consumption are tested against native disposable PostgreSQL. The root now uses
the same Atlas bootstrap; desktop SDK fallback and guest RAM-only behavior stay.

Real SDK browser tests use test ECDSA keys and provider HTTP fixtures, including
two completely independent browser contexts. Existing SDK fallback tests now
explicitly model a desktop user agent; mobile/PWA behavior is exercised in the
new real-SDK handoff suite. No authentication assertion was relaxed. Official
provider consent / physical iPhone return is not claimed.

Read-only public deployment/configuration and aggregate server logs were checked.
Production advisories showed only the existing no-policy RLS informational
notices ([reference](https://supabase.com/docs/guides/database/database-linter?lint=0008_rls_enabled_no_policy)), matching the service-only policy. No production schema, grant, function
or data was changed. SQL -> function -> Atlas entry publication is an explicit
rollout prerequisite in [the handoff runbook](../docs/LINE_LOGIN_HANDOFF.md).
Primary review only; no independent external signoff. Actual checks are in the PR.

## Previous follow-up: LINE login handoffs and bounded explicit startup (2026-10-26)

The pre-router gate recognized only OAuth code/error returns with a state query
parameter. It missed LIFF primary liff.state/referrer and credential-fragment
handoffs, which the query router could normalize away before SDK initialization.
It also imposed a state requirement that the SDK's code/PKCE processing does not
require. Supported LIFF markers now reach SDK init before routing; consumed credential
fragments are then removed without retaining them in a canonical route; arbitrary
unmarked code parameters still do not initialize login or grant any access.

An explicit login click previously waited without a bound if SDK init stalled.
Its 15-second wait now ends with a retryable message while sharing the unresolved
SDK init. The timed-out click cannot later call provider login; only a fresh
click can continue once the SDK becomes ready. Callback startup still preserves
the URL and uses the existing recovery screen instead of rendering over init.

Public LIFF configuration was checked without cookies/tokens: the existing
endpoint covers Atlas and includes openid/profile. A downloaded official SDK
2.31.2 completed init and generated the expected PKCE authorization request in
an isolated browser using static public fixtures; all provider navigation was
blocked before leaving the fixture. An anonymous read-only authorization request
accepted the Atlas return path. Supabase aggregate logs showed normal user-settings
responses, with no account/token contents queried. No provider configuration,
production account, grant, database, function or deployment was changed.

Seven unit regressions failed on the prior implementation (six handoff shapes
and the stalled click). Browser coverage checks URL ordering, explicit retry,
late completion, server-grant validation and existing guest/account isolation
on desktop, mobile Chromium and iPhone WebKit. Actual results are in the PR.
Primary review is recorded here; independent signoff and successful real-account
consent / physical iPhone return-to-PWA verification are not claimed.

## Current follow-up: free self-use PWA (2026-10-26)

The existing manifest already supported standalone display; installation was
undiscoverable, ordinary browser sessions could never authenticate, and an open
installed app had no deployment-version check. Settings now provide iPhone/iPad
Safari instructions, LINE-browser escape/copy guidance, explicit Android native
prompts with honest cancellation/completion state, and public build-version
checks. Safe-area-aware dialog bounds support portrait and landscape. Existing
manifest identity, scope, icons and the normal GitHub Pages deployment remain.

Browser/PWA LINE authentication is explicit. Guests neither load LIFF nor
persist application actions. Recognized callbacks await SDK initialization
before routing; a bounded recovery screen preserves the callback if it stalls.
Only the existing server-verified access policy enables device/cloud stores.
Signout invalidates retained token callbacks and isolates the workspace without
deleting saved account drawings; inside LINE it does not call unsupported SDK
logout. Fresh external launches require tapping login to recover the SDK
session and reverify permissions. The existing public access endpoint rejected
an invalid test token with HTTP 401; no production account or grant was changed.

Version metadata and HTML carry the same deterministic build fingerprint.
Checks use no credentials or app storage, reject other scopes/invalid responses,
and never automatically reload over drawing work. Explicit reload retains the
route and discloses that guest work is temporary. The screener keeps its worker
retirement and no-background-cache policy; current installability does not
require a worker. No offline-launch/new-market-data or background-alert promise
is made. There are no new paid services, packages or native toolchains.

Primary review accepted fixes for safe-area scrolling, non-blocking LINE timeout
recovery, unsupported inside-LINE logout and compact login explanation layout.
Read-only review found that LINE's user agent would restart a stalled login
after the guest-recovery link. An explicit RAM-only guest URL now suppresses
identity initialization and refresh until a new login click; it cannot grant
storage, and is removed from subsequent OAuth redirects.
The first full PR run found that the new 44px account actions reduced the
landscape chart below its existing minimum. Short landscape chart headers now
use smaller outer spacing, preserving the account touch targets and the
unchanged chart geometry assertions.
Tests cover platform instructions, native prompt outcomes, standalone detection,
icons, update/reload errors, guest zero-persistence, denial/mismatched grants,
callback ordering/cancellation/timeouts, token expiry/signout and restoring
saved drawings after a fresh launch and explicit reauthorization. Actual totals
and exact-head CI results are recorded in the PR. The runbook documents real
device installation and LINE-provider prerequisites; mocked WebKit is not a
physical iPhone installation or successful real provider login. No external
independent signoff, merge or deployment is claimed.

## Current follow-up: market charts, navigation recovery and concise analysis (2026-10-25)

Market index previews now use the report's configured SMAs at 2px, retaining
full-history warmup, and display an independent volume scale. Native pan/pinch
and explicit zoom/reset controls operate inside the card; dedicated links open
the full workspace. Passive stock previews and individual-stock indicator
defaults remain unchanged. Interactive market charts retain attribution.

The reported navigation blackout was not reproduced in a fresh desktop load of
the exact published assets fetched with TLS verification. A reproducible missing
lazy-bundle case is now handled by route boundaries: navigation stays mounted,
an actionable fallback replaces the failed page, and explicit reload retries
the current deployment. Hidden workspace failures remain inside the hidden host.
A real MarketDataProvider/MarketTiming import cycle was removed using leaf
timeframe metadata, preserving public exports. Production builds now reject
cyclic cross-chunk reexports; an in-memory restoration of the old cycle fails
that gate. This is an eliminated risk, not proof of the user's precise cause.

Commodities include genuine Binance spot BTC/USDT, with USDT quote currency,
BTC base volume and completed UTC daily sessions, including weekends. Its
permanent record and hash/pair-validated dated supplement are reviewed source
records; existing published pair snapshots remain authoritative. No BTC/USD
substitution, browser exchange dependency or source-archive rewrite is used.

Volume analysis presents directional ratios first, then centered anomaly
controls. The two volatility values are larger independent cards. Shared
explanations use compact collapsed controls; per-stat help sits beside the
metric title, and accounting notes follow the financial charts. Observation
dates, stale/unavailable states, errors and meaningful empty states remain
visible. Root accepted and corrected attribution, hidden-boundary containment
and explicit BTC unavailability handling during implementation review. Read-only
agent review also identified a malformed Binance row escaping the retention
path; row schema validation now converts it into a source failure, preserving
the existing CSV and candle snapshot. A regression replays the malformed row.

Focused browser regressions cover configured MA/volume painting, native chart
interaction, repeated navigation, missing chunks/reload, BTC source boundaries,
analysis order/centering, large volatility cards and note expansion by keyboard.
Actual test totals and exact-head Actions results are recorded in the PR.
This package records primary review and implementation-agent contributions;
it does not claim independent sign-off or physical-device verification. No
merge or deployment was performed.

## Current follow-up: retain valid market data during closures (2026-10-25)

The deployed Sunday report had an empty Taiwan full-market scan and zero-count
breadth. The daily CSVs had acquired market-wide zero-volume placeholders dated
2026-10-23, while real trading ended on 2026-10-22. Scanning applied its unchanged
volume floor to those placeholders; breadth selected their modal date; filter
metrics also consumed the extra bar. Full-universe data itself remained intact.

A shared read-only session projection now excludes weekends and broad,
known-zero market dates before scan, metrics, custom-group and breadth analysis.
Weekday inference requires independent histories and adequate recent coverage;
any positive or unknown volume prevents that inference. A halted individual
stock on an active market date is not rewound. Taiwan and US cohorts remain
separate. Raw caches, permanent archives, report volume thresholds, same-date
filter guards and public-owner permission checks retain their existing behavior.
Partial breadth refreshes preserve the other market's prior valid snapshot.
Scan groups display their actual observation date alongside existing metadata.

The recovery CLI prepares separate review files only. It validates retained scan
prices/volumes against current raw histories, requires the latest genuine
session, keeps original metrics, computes the newly added complete-window
average volume, and rebuilds breadth. The actual replay restores all 92 saved
Taiwan candidates without rejection and breadth of 1,949 stocks (MA20:
494/1,947 = 25.4%; MA60: 720/1,945 = 37.0%), dated 2026-10-22. Other markets and
groups remain byte-equivalent as JSON values. Source hashes and recovery
provenance are in `docs/closed-market-recovery-proof.json`; the browser fixture
contains a documented three-row real excerpt. Generated repair artifacts belong
on a separate PR targeting `generated`, never in the source PR.

Primary self-review checked sparse/unknown-volume data, long closures, individual
halts, cross-market isolation, missing-source retention, mismatched saved rows,
input immutability and the early public-owner privacy guard. The existing CSV
cleaners converted missing volume to zero; their analysis views now retain the
unknown-volume lineage before the closure inference, with an actual-CSV reader
regression. New browser cases
cover Sunday and long-closure clocks, breadth, candidates, average-volume and
prior-session-volume filters on desktop, phone Chromium and iPhone WebKit.
Actual verification totals and exact-head Actions results are recorded in the
PR. No independent review, physical-device verification, merge or deployment is
claimed.

## Current follow-up: index directional volume above market entry rates (2026-10-25)

Taiwan and US market pages now show an index-volume card directly above full-market entry success rates. The card defaults to the market's first configured index, offers every configured index in that market, and exposes the existing 5/10/20-session directional ratios immediately. It contains no abnormal-volume calculation or RVOL thresholds. Stocks retain their abnormal-volume controls and share the unchanged directional-ratio calculation and presentation.

The analysis and overview candles share one daily request, including its source/as-of/cache metadata. Calculations use each selected index's own completed daily bars, capped at both the current time and the response's original observation time so an old pre-close response cannot acquire a completed session later. Zero volume, invalid OHLC and unverified jumps over 40% break adjacent comparisons; flat prices and equal volumes retain the existing denominator rules. Missing directions are N/A. Index changes clear prior values while loading, failed requests can be retried, and source descriptions remain folded.

Regressions cover exact directional numerators/denominators, window boundaries, zero/invalid data, Taiwan and DST-sensitive US closes, stale pre-close responses, shared-request deduplication, retry recovery, correct card order, index/market isolation and three browser profiles. The primary engineer performs self-review; independent or physical-device sign-off is not claimed. Final validation belongs in the PR, which must remain unmerged and undeployed.

## Current follow-up: compact normal chart on phones (2026-10-25)

The valuation explanation is now a floating info control immediately to the right of the P/E values. K線, 財務, 波動率, 價量 and 建議均線 share one compact row; the volatility menu retains both existing calculations and their explanations. The chart's volume menu mounts the analysis directly, while financial-page disclosures retain their existing expandable presentation.

The primary engineer accepted the first CI finding that compact chart tabs must retain the existing 36px minimum touch target. Their outer padding is removed on phones, preserving the compact row height and the original financial-navigation assertion.

Chart-route layout allocates the remaining height after the account notice and any legacy-import content. The normal chart extends to the top of site navigation; market-source details are available from an info control beside refresh instead of reserving footer rows. Actionable legacy import prompts retain their readable minimum chart area. The engine and calculation/storage boundaries are unchanged, with resizing handled by the existing observer and public Lightweight Charts APIs.

Browser coverage measures button alignment and P/E help placement, verifies the real chart canvas resizes with its host, checks the normal chart's bottom edge against navigation, and exercises 320/375/390px portrait, landscape, resized viewports and safe insets. Opening either explanation must leave the plot height unchanged; opening 價量 must show results without another disclosure click. Existing stock switching, MA toggles, drawing and fullscreen regressions are included in validation. This follow-up uses primary-engineer self-review; no independent or physical-device sign-off is claimed. Final checks are recorded in the PR, which remains unmerged and undeployed.

## Current follow-up: visible monthly history and reversible MA choices (2026-10-25)

The existing generated report still had weekly cohorts and no monthly points. Full-market output and old full-market parsing now omit the weekly cohort. A real historical replay is committed in `docs/report/breakouts-backfill.json`, with its source and calculation proof beside it. The latest-report loader lazily bundles that record and supplements a missing history only when the market date and all parsed calculation parameters match. Live latest statistics, explicit newer histories (including gaps), and original saved reports remain authoritative. The recalculation time is disclosed in the existing collapsed explanation.

The replay validated 3,480,830 archived OHLC rows at archive commit `4c934296ac3bb1003d0d4a7f106d21a099cddb87`, restored 7,328 rolling histories, and fetched the complete official Taiwan and Nasdaq lists. It physically clipped Taiwan at 2026-10-22 and US at 2026-10-23 to match the existing report, then recalculated April through September plus the reference date with the unchanged engine and coverage gates. All fourteen market/date points pass 90% coverage: Taiwan 98.13–99.29%, US 96.07–98.60%. Each method has complete samples for all four outcomes. A separate input comparison confirmed that applying the existing main correction journal produces exactly the same 7,328 input frames; its sole quarantined session is already absent from the archive inputs. No source archive or production report was written.

Volume analysis is an independent chart-header control alongside ATR20%, average amplitude and recommendations. Official disclosures remain last and subdued inside recommendations. Candidate MAs now toggle on/off, preserving locked instances and other stocks/timeframes. Mobile analysis controls occupy their own row so all four controls remain reachable without covering the chart/financial tabs or bottom navigation.

Primary engineer accepted and fixed two review findings: an incompatible signal definition must never acquire the saved history (full parameter and box-threshold checks), and mobile controls must not overlap the stock tabs. Browser geometry assertions now reflect the accepted independent analysis row while retaining overlap and overflow gates. Source proof, immutable-input checks, shared-load/refresh/error handling, archive isolation, actual bundled historical values, individual MA persistence, and three browser profiles have regressions. Final checks are recorded in the pull request; no external sign-off, merge or deployment is claimed.

## PR 171 chart and research follow-up (2026-10-24)

This follow-up makes all moving-average candidates individually applicable, defaults newly added chart MAs to fixed 2px widths, and seeds fixed-stock editing from applied daily SMAs only. Existing explicit styles and stored preset data remain compatible. The unused preset UI is removed because indicators already belong to each stock/timeframe; the chart-local shortcut list is now labelled 圖表收藏, with its purpose explained separately from the condition-tracking console lists.

The two daily volatility values are independent controls next to 建議均線. Its floating menu contains the MA candidates, then volume analysis, and subdued official disclosures last; panels stay within the available viewport above navigation. Directional volume ratios compare actual adjacent session volumes while abnormal-volume RVOL20 remains unchanged. The backtest UI uses one SMA/EMA with independent upper-entry and lower-exit percentages, closed-bar crossings and unchanged next-open execution.

Full-market reports recalculate six prior monthly reference dates from cached bars, truncating the input at every date and retaining listing/coverage/sample rules. The UI replaces the near-week switch with monthly histograms, dated current values and a default five-month view. Missing historical coverage is a gap; older generated reports explicitly await the new monthly payload. Current listings imply survivorship bias, disclosed in the calculation note. Historical raw archives remain immutable. Financial column charts expose time zoom, pan and reset while preserving original values, gaps and YoY alignment.

Read-only peer findings returned to the primary engineer and explicitly accepted: support long Taiwan holiday closures when selecting prior reference sessions; include displayed volatility percentages in accessible button names; dismiss a sibling popup during keyboard focus navigation. Each fix has a regression. Verification results and the exact-head Actions run are recorded in the PR. No merge, deployment or production data collection is authorized by this change.

PR 169 had already been merged before this follow-up, so these changes are reviewed separately in PR 171. The broader drawing regressions also refresh two stale expectations from the existing readable-axis/gesture-status design: axis width follows the configured font size and still reserves most of the plot, and picker geometry compares the same active-tool state before and after opening.

The first exact-head CI run exposed moving world candle CSVs paired with frozen browser-fixture metadata. The fixture reader now clips retained real bars at the frozen data date and checks its terminal date/close; the OHLC assertion is unchanged. Real full-market monthly generation completed successfully in 13m31s (TW 1,945/1,981 and US 5,273/5,348 valid current-session histories), but the following research checks exhausted the old 15-minute job budget. That job now allows 30 minutes for the expanded workload with all coverage and result checks intact. Touched calendar filters use pandas' equivalent `day_of_week` property to avoid deprecated-alias warning spam.

## PR 169 follow-up: Pages disclosures and collector cache (2026-10-24)

The unmocked Pages smoke now expands the SEC 8-K coverage note before its existing visible `CIK 對應` assertion. The other smoke targets remain visible outside the collapsed provenance, stat notes and chart legends; their assertions are unchanged.

The optional daily watchlist job restores the newest `universe-full-v1-` daily-bar cache through `actions/cache/restore` only. The collector prefers `data/<symbol>.csv`, then reads the cache's `bars/<symbol>.csv` only when the primary file is absent, with the existing CSV parser and report-session alignment. Missing fixed references still preserve observations and now name the affected symbols. Filesystem-backed tests cover cache-only Taiwan and US stocks, excluding newer sessions, primary-source priority and both sources missing.

Local validation: 1,151 unit tests, lint, normal/Pages builds, 10 disposable PostgreSQL permission tests and all 10 offline integration suites (238 tests) passed. Browser and final CI outcomes are recorded in the PR. No production collector, deployment or merge is invoked.

## Atlas interface refinements (2026-10-24)

The requested twelve changes compact financials, remove automatic chart MAs, expose archived entry-success calculations, use 20-session average share volume with Taiwan lot display, align fixed-MA filtering across saved-list evaluations, and reduce permanent explanatory text. [Scope, review triage and data boundaries](docs/UI_REFINEMENTS_2026-10-24.md) document the final behavior. Review findings were returned to the primary engineer and explicitly accepted before implementation. Final verification is recorded in the pull request; no external review, deployment, merge, or physical Safari sign-off is claimed.

## Current review: account storage authorization (2026-10-23)

Guests and ungranted LINE users can use chart drawing, groups, stock MAs and lists in memory without app-managed persistent writes. The verified owner alone can choose none/device/cloud grants; owner identity is enforced by the server. Device mode scopes all personal storage and disposable caches by account and mode. Account/policy changes replace the workspace and cancel stale operations. No shared legacy record is automatically adopted, migrated, deleted or uploaded. Both Edge Functions and SQL enforce cloud permission, and scheduled consumers reject ungranted private operations and other-account public artifacts. The bounded policy table is changed only by explicit owner actions, never by login. A device-mode owner can still administer grants. Mode-specific notices and non-cloud list renaming preserve usable guest/device behavior.

The PR also provides an explicit one-click legacy import, so upgrading requires no manual export backup. After server verification, device/cloud users can inspect source counts on the console or chart page and choose Import or Not now. Legacy IndexedDB is read without an upgrade; known unscoped localStorage settings are validated separately. Import merges missing items into the current account/mode and keeps the account version on conflicts. Source records remain untouched for retries or a second account, while per-account/browser import or dismissal markers suppress repeated prompts. The console storage notice can show the prompt again. Guests/none never inspect or import legacy data; cloud copies use the existing server-checked sync. Authentication, cache and old sync-binding metadata are excluded. An account load/validation failure blocks legacy merging rather than treating unread account records as absent.

Legacy-import verification: clean `npm ci`, full Vitest 96 files / 1,133 tests passed; the subsequent failed-account-load guard and coordinator/sync regressions passed 43 focused tests. Typecheck, lint, normal and screener Pages builds passed. The legacy import and account privacy browser selection passed 33 tests, plus 3 additional server-only cloud drawing cases: 36 passed, zero failed, across desktop Chromium, iPhone-size Chromium and iPhone WebKit. Tests cover v1–v4 read-only source migration, no automatic import, guest/none source-read denial, current-account conflicts, repeat imports, another account on the same browser, markers/reopening, grant changes and in-flight cancellation. Phone prompt screenshots were inspected for readable counts/buttons and chart visibility; this is not a physical-device sign-off. Final exact-head CI results are recorded in the PR.

Implementation boundaries: [ADR-016](docs/architecture/ADR-016-account-storage-authorization.md); [deployment, retention and management instructions](../docs/ACCOUNT_STORAGE_PERMISSIONS.md). Production SQL, both functions and service deployment have not been executed. Do not merge or claim the public website is updated. Device data cannot be remotely erased; no claim is made about browser-owned history/HTTP cache or LINE infrastructure logs.

Verification checkpoint after integrating main: 1,062 Vitest tests passed, including actual Edge handlers, account access/expiry and persistent storage separation; the three added worker-retirement tests also passed. The full Python CI suite passed 1,601 tests. Disposable PostgreSQL 17 integration passed 10/10, including revoke/write serialization and direct-table privileges. The initial focused desktop Chromium, iPhone-size Chromium and iPhone WebKit run passed 27/27. Typecheck, lint, normal and screener Pages builds passed. Final exact-head CI and complete browser results are recorded in the PR. No independent-model review or physical-device sign-off is claimed.

The broad browser run exposed a pre-existing race: a hidden lazy panel assertion succeeded before its chart header mounted, then its synchronous size measurement read a null element. The test now explicitly waits for the header and valuation before retaining the same size assertions. Cloud-chart mocks also intercept drawing requests so test tokens never reach production. A blocked CacheStorage/unregistration cleanup now allows the RAM workspace to render; unit coverage checks both denied cleanup and preservation of unrelated app caches.

The full site sweep also reached a previously unselected heatmap long-press test that called Chromium-only CDP in WebKit. Chromium retains its native touch dispatch; WebKit now exercises the DOM touch-pointer sequence and release-click suppression with the same tooltip, URL and no-dialog assertions. This is not a physical WebKit touch-hold verification. Heatmap regressions are now included in the PR workflow rather than skipped.

Earlier validation corrected an existing world candle/CSV mismatch using all 11 actual sources dated 2026-10-22. The subsequent main generated-branch cutover now owns those regenerated snapshots: this branch follows main and does not reintroduce removed generated copies. Retained world CSV records remain on main; current generated snapshots and offline fixture readers are validated by CI. No K-line history was removed by the legacy import.

## Integrated main: generated-branch PR 2 (2026-10-23)

Generated report copies leave main while source, retained records, old LINE PNGs
and history remain. Unit and browser research consumers now use frozen source
excerpts and retained world CSVs; CI additionally validates restored live inputs.
See [scope, provenance and Pages byte proof](../operations/generated-branch-pr2.md).
No UI, chart engine or generator behavior changes. Local/CI results are recorded
in the PR; no independent review or physical-device Safari sign-off is claimed.

## Previous review: compact chart header (2026-10-23)

The volatility row, its explanation, and the recommended-MA row and summary added five rows under the P/E and shrank the phone chart to about 260 px. `ui/StockStatsMenu.tsx` replaces them with one "波動・均線" button (beside the P/E on desktop; on the existing K線／財務 row on phones via a new `stats` grid area) whose panel floats over the chart and closes on Escape or an outside tap (dialogs opened from it do not close it). Both components stay mounted while closed, so data loads as before. Measured with the site e2e mocks: phone chart 260 → 353 px, desktop 553 → 616 px. `MaRecommendation` no longer has its own disclosure and now shows each pick's structural score and every candidate's score, with a note that the starred pick is chosen by the reversal-return gate and is not always the highest score.

Local verification: typecheck, lint, production and Pages builds passed; Vitest 83 files / 980 tests passed. Playwright desktop and phone Chromium for the full `atlas-review.yml` site selection: 149 passed, 1 pre-existing skip. Specs were updated for the new interaction (open the menu first; close it before tapping the toolbar it covers on phones) and assert the button shares an existing header row with no horizontal overflow; no assertion was removed. WebKit runs in CI only. No physical-device or independent review sign-off is claimed.

## Current review: ma-selector recommended moving averages on the chart (2026-10-22)

The chart header shows ma-selector's weekly recommended SMA for the symbol (short 15–33, medium 34–45, long 46–110) from `report/ma-selector/<SYMBOL>.json`, written by the new `ma-recommendations.yml` workflow from the public ma-selector repository (its production selector, unchanged; companion branch `claude/atlas-integration` there adds the batch script, `?ticker=` prefill and a link back to this chart). "套用到圖表" adds only the missing picks as daily SMA indicator instances (by id, never MA1/MA2) and switches to 1D; existing indicators, locks and other timeframes are untouched. "固定為個股參數" reuses the console's `FixedStockParameters` dialog (new `prefill` option keeps the picks in the input and shows the saved values separately) and saves `ungrouped` through the existing LINE-verified `stocks.save`. Missing files, SPA fallbacks and HTTP/network errors show a link to compute the symbol live in Streamlit instead; no values are invented.

Local verification: typecheck, lint and production build passed; Vitest 79 files / 945 tests passed (5 new). Playwright desktop and phone Chromium: the new `ma-recommendation.spec.ts` (apply, timeframe switch, fixed-parameter save payload, missing state, no horizontal overflow) plus stock-volatility, parameter-console, unified-console and site specs passed (52 cases). WebKit was not run locally; the spec is added to the `atlas-review.yml` selection. The weekly workflow has not run yet, so no live recommendation file exists until it is dispatched after the ma-selector branch merges. No physical-device or independent review sign-off is claimed.

Review scope: `src/report/maRecommendation.ts`, `src/ui/MaRecommendation.tsx`, `src/ui/FixedStockParameters.tsx`, `src/app/App.tsx` (one line), `src/ui/workspace.css`, `tests/ma-recommendation.test.ts`, `e2e-site/ma-recommendation.spec.ts`, `../.github/workflows/ma-recommendations.yml`.

## Current integration review: PR #148 with daily volume (2026-10-21)

Merged main `6b348b69758a330404b8bc73e03909d41c6803aa` into the composition branch with a merge commit, retaining PR #149's optional daily share-volume filter and all repeated quarterly/annual EPS and revenue conditions. `vol:N` is serialized alongside every fundamental token, evaluated inclusively with AND, and preserved by URL sharing, separate TW/US memory, local saved strategies and cloud validation. Draft volume-chip removal clears its custom input; Reset clears both volume and growth editor state.

CI run 39563277621 / job 119099356068 failed the same short-viewport Apply regression on desktop Chromium, phone Chromium and iPhone WebKit (152 passed, 3 failed, one pre-existing skip). The failure was reproduced locally: the non-shrinking navigation and selected-chip area exhausted the 280px viewport and pushed the footer below it. The new flex content wrapper lets navigation, chips and conditions share scrolling when the visible viewport is short, while the header/footer remain fixed. Short mode follows visualViewport height, including keyboards that do not resize the layout viewport. No existing test was removed, skipped or weakened.

Added combined-filter regressions cover an exact 1,000,000-share boundary, below-threshold and missing volume, each independently failing annual EPS gate, missing-data policy, independent chip removal, route round trips, fresh-context shared links, separate market memory, saved-list reload/evaluation, reset, and cloud strategies longer than 300 characters. All four repeated quarterly/annual EPS/revenue gate types are checked with volume. Browser coverage also asserts the complete Apply button fits a 280px viewport with stacked conditions and simulates a keyboard shrinking only visualViewport.

Local verification: 940 unit tests passed; lint, production and Pages builds passed; all five CI offline Python integration suites passed (9 + 38 + 6 + 22 + 18 cases). All nine final focused browser cases passed: combined filters, the unchanged short-viewport regression, and the visualViewport-only keyboard case, each on desktop Chromium, phone Chromium and iPhone WebKit. WebKit was downloaded successfully through its official fallback URL; its missing system libraries were extracted under /tmp and its downloaded launcher preserves LD_LIBRARY_PATH. These are local environment setup only, with no CI or browser-test exclusions. The full CI browser selection and fundamental regressions are also checked separately. No physical Safari or independent reviewer sign-off is claimed.

## Original composition review

The filter drawer uses orange accents, category navigation, removable draft chips and growth-condition cards. EPS and revenue gates can each have multiple quarterly or annual instances, combined with AND. Repeated `eps`, `epsy`, `rev`, and `revy` URL tokens preserve these instances. Removing the first instance promotes the next instance of that metric; saved single-condition strategies remain compatible. Malformed growth tokens are ignored without erasing valid conditions.

`acc:1` retains quarterly EPS acceleration; `accy:1` selects annual acceleration. Both tokens require both periods to accelerate. Each compares the latest two consecutive YoY slots for its period, with the existing turnaround and missing-data policy and no cross-period fallback. Row detail tooltips include every stacked gate. The existing EPS streak is kept in a collapsed advanced section: unlike an annual gate, it requires YoY strictly above zero and stops at missing years or flat/declining EPS.

Filter limits increase from 300 to 2,000 characters consistently in routes, local/saved-list validation and the user-settings Edge Function. Existing persisted strings require no migration. Cloud support for longer strategies requires deploying the changed Edge Function. No deployment is claimed.

Original PR verification before integration: clean `npm ci`, full unit suite (928 passed), production build and lint/typecheck passed. All 38 desktop/mobile Chromium filter cases passed, including no horizontal overflow, annual-vs-quarterly acceleration, stacked EPS/revenue rules, preview counts, reload, per-instance removal, draft cancellation and reset. After the final extra-gate input correction (clearing a threshold keeps its card available for editing), all 8 focused desktop/mobile regressions passed and lint/production build passed again. WebKit could not be installed because the managed outbound policy rejects both official download hosts with HTTP 403 (Domain forbidden). No Safari or independent review sign-off is claimed.

Review scope: `src/pages/screenerFilters.ts`, `src/pages/screenerItems.ts`, `src/pages/ScreenerPage.tsx`, `src/ui/FilterSheet.tsx`, `src/ui/filter-sheet.css`, `src/app/routes.ts`, `src/watchlists/model.ts`, `../supabase/functions/user-settings/watchlists.ts`, and the screener unit/browser regressions. Confirm AND behavior, independent annual/quarterly acceleration, per-instance removal, URL and saved-strategy restoration, draft cancellation/reset, missing data, turnaround handling and phone overflow.

## Integrated review: optional daily share-volume threshold (2026-10-21)

Daily collection does not filter the Taiwan ticker list by traded shares, so low-volume and zero-volume CSVs continue updating. After all CSV downloads/updates, the daily LINE report's Taiwan `tw_all` MA20 list requires the latest bar's volume to be at least `TW_MIN_VOLUME = 1_000_000` shares. This report-only threshold applies to both `.TW` and `.TWO`; the US S&P 500 MA20 list has no volume threshold. The full-market screener data remains unrestricted by volume, and its optional page filter is unchanged.

The screener's 「每日成交股數」 condition defaults to unrestricted. Presets and a custom non-negative integer input use shares in both markets (1 Taiwan lot = 1,000 shares). A positive threshold is inclusive; empty/zero clears it. The `vol:N` URL token uses the existing per-market filter storage, chip removal, reset and sharing paths. Missing share counts are excluded when an available threshold runs; groups without share data show the existing unavailable-condition treatment. Invalid custom inputs block Apply.

Report-only follow-up regression coverage confirms new and existing low-volume listed/OTC stocks are downloaded and written to CSV while excluded from `tw_all`; exactly 1,000,000 shares qualifies, earlier bars do not determine the threshold, and low/zero-volume US stocks still match the MA20 report. README and universe metadata distinguish unrestricted collection from the Taiwan LINE report's minimum. Full Python verification: `python -m unittest discover -s tests -v`, 1,354 tests passed in 134.863 seconds. The screener-page source, frontend tests and browser tests were not changed by this report-only follow-up.

Verification: `npm ci` from the existing lockfile/cache; 920 Vitest tests passed against latest main; lint and TypeScript checks passed; normal and Pages builds passed (`VITE_PUBLIC_BASE=/my-stock-screener/atlas/`). Python collection/metrics/full-universe regressions: 88 passed. Final browser cases: 6 desktop/mobile Chromium plus 3 iPhone WebKit passed. Reviewed screenshots in `.cache/volume-filter-screenshots/` confirm the custom input and preset layout fit the mobile sheet. Earlier browser attempts exposed incorrect test expectations for matched/unmatched counts and filtered totals; corrected fixtures/assertions were rerun. WebKit required locally extracted libraries and a downloaded launcher adjustment to preserve `LD_LIBRARY_PATH`; these are environment setup only. Browser tests use synthetic data and do not establish physical-device behavior or live full-market refresh performance.

The changes are based on main `674bdaa77`. The original audit recovered 23,211 bars in the older workspace; after retaining newer main data, this PR inserts 16,606 bars into 630 CSVs, preserves all existing main rows, and does not recreate 31 files removed by main. The report records both the prior audit summary and the integration baseline. Backfill and OHLC cleanup regressions add 6 passed Python cases to the 88 collection/metrics/universe cases above.

Independent review is unavailable; no independent sign-off is claimed. The public site will receive the selector when the normal publishing workflow runs.

## Previous review: three entries and four success rules (2026-10-21)

User authorized updating PR #147, including the earlier ATR20%/mean-intraday-range feature, the reviewed substantial swing definition, three entry methods, four success rules and a styled comparison panel. Do not merge or enable auto-merge.

Swing waves require a close rebound of 2 × Wilder ATR20 from a trough, followed by a close reversal of 2 × the extreme-date ATR from the highest wick. Distances are frozen at extrema and confirmations become usable next bar. Sideways micro-pivots do not replace a reference. A strict intraday break is recorded as an attempt. A close below key + 0.1 × Wilder ATR14 fails all four outcomes but keeps the same wave high armed; later days may retry. A qualified close consumes that high. Frozen real-data regressions include MU's failed September 21 / retried September 22 entry, 3230, 3287, VEEV and 2305. No complete historical Livermore/1-2-3 system is claimed.

All methods share one five-complete-market-session cohort (D+1 through D+5). Rule 1 survives key −5%; rule 2 exceeds the signal-day high on D+1; rule 3 resolves the FIRST stop/target/next-day-high event, or succeeds after five-day survival; rule 4 requires target +5% AND next-day higher high, without an added −5% veto. Signal-day close failure overrides all. Opening gaps establish known order; otherwise opposing events on the same daily candle conservatively lose. Resolved first-event outcomes never change with later price action. Pending/missing observations never become failures. Legacy as-of-profit fields are retained for compatibility and never shown as the four new rates.

The market panel has a four-choice outcome selector, three method cards, exact numerator/cohort counts, pending/missing counts, and a collapsible 3×4 comparison matrix. It supports keyboard/native button interactions, phone targets, horizontal overflow containment, empty/pending/partial/legacy/error states and a short shared-failure explanation with detailed methodology. Old report versions wait for recomputation rather than relabelling earlier rates. Preview images use the production pivot trace and explicitly shade missing stock candles; guessed fixed-offset pivot dates are not used.

The full-market builder still restores complete exchange lists/histories, never shrinks its denominator to local CSVs and preserves the previous file if coverage is insufficient. PR CI recomputes a real artifact read-only; the resulting verified JSON is committed separately. Local subset trials are never published as full-market results. No production account, database, cache or notification writes are made.

Local verification: full Python suite 1,395 passed, including 84 focused breakout checks (38 shared/legacy, 6 full-market, 22 wave, 18 new outcome cases). Lint, typecheck and both builds passed; 20 desktop/phone Chromium breakout and volatility cases passed. All 927 frontend tests passed on the final full run; final CI results are recorded in the verification file and PR description. No independent reviewer or physical Safari sign-off is claimed.

Verified data: the real report from read-only run 39568611989 / job 119116912119 restores cache universe-full-v1-39433983829-1, with the artifact digest and full 3×4 results in the verification record. Both markets are dated 2026-10-19, with TW 1,948/1,979 and US 5,282/5,347 valid/listed stocks. Real-statistics desktop/phone renders match the artifact and have no runtime errors or horizontal overflow.

## Previous review: daily volatility and breakout entry methods (2026-10-20)

Individual-stock chart headers show Wilder ATR(20)% and the mean of the last 20 daily (high-low)/previous-close percentages below P/E. They request daily bars through the selected normalized provider independently of the chart interval, exclude unfinished sessions, require 21 valid bars and use the last daily close for ATR%. Symbol/provider/reload identity and cancellation prevent old values leaking into a new request. Expandable help shows formulas, the data date, cache status and price-basis limitations. No chart engine or drawing model changes.

Markets displays confirmed swing-high breakout, 20-day box breakout, and EMA20 upward crossing. Swing highs use a two-left/two-right local turn (rightmost equal high on plateaus), confirmed only after the right candles close and eligible from the following bar. The latest confirmed swing high persists until another pivot is confirmed; it never rolls off at an N-day boundary. A strict intraday break triggers even if the close falls back below the reference, without volume, a higher-low/full-123 requirement or a ten-day cooldown. Each pivot contributes only its first break; separate pivots can contribute multiple events in a window. The 20/60/120-day selector and rolling-high substitution are removed.

Swing stop-entry is approximated by max(open, pivot): a gap cannot fill at the lower old reference, and a failed intraday break cannot fill cheaply at that day's close. These are daily-bar research assumptions, not verified tick fills; no fees/slippage/minimum price increments are simulated. Box/EMA retain close entries, their existing cooldown and first-event policy. All rates require three trading days of maturity and mark to the report-date close. Full-market reports publish exactly these three methods; legacy N-day results remain in the internal engine tests only and are never relabelled as swing statistics.

All three methods now scan the full-market universe: Taiwan listed/OTC ordinary shares and US exchange ordinary shares/ADRs, using the existing universe-full listings and completed daily-history cache. Entry success is profitable mature signals divided by mature signals. The separate market up-rate and comparison are removed from the UI. Coverage reports the entire listing, loaded/missing histories, current valid bars and stale/non-trading stocks; per-method history eligibility is shown separately. No signal, unavailable history and unmatured signals are not failures. Legacy engine benchmark fields remain for compatibility but are not shown.

The full-market offline builder never shrinks the universe to available CSV names or falls back to S&P 500. It requires fresh complete exchange lists and at least 90% valid daily-bar coverage before atomically replacing the report; otherwise it preserves the prior file. Legacy partial-market reports are hidden. Production report generation moves to universe-full.yml after full-cache refresh, and the old limited-universe schedule step is removed. PR verification restores the default branch's existing cache read-only, builds the real full-market report and uploads evidence; it does not update the cache, production data or notifications.

See [calculation and verification record](docs/VOLATILITY_BREAKOUT_VERIFICATION.md). Independent review and physical Safari verification are not claimed. Submit for PR review only; do not merge or enable automatic merging.

## Historical review: parameter console follow-up (2026-10-20)

Selected watchlists now auto-save authenticated settings and delete cloud-first through a serialized per-list queue. Permanent stock MAs are dormant ungrouped stocks records; they survive list/member removal and only override an active member's defaults. The daily report and breakout consumers both exclude dormant rows. The Edge Function requires ATLAS_FIXED_PARAMETERS_ENABLED=1 after consumer deployment to avoid old monitor builds treating the new reserved group as active.

The parameter list restores search and group filters with an approximately five-row scroll area. Native edit/delete dialogs keep errors visible and provide confirm/cancel. Review [ADR-015](docs/architecture/ADR-015-fixed-stock-parameters.md) and the rollout in [UNIFIED_CONSOLE.md](docs/UNIFIED_CONSOLE.md). Actual offline test/CI results are recorded in the follow-up PR. Production deployment, real-account acceptance, physical Safari and independent review remain unverified.

## Historical review: unified console extension (2026-10-20)

The user explicitly authorized the unified parameter console, multiple saved screening/manual lists, last-opening membership comparisons, optional Supabase persistence and existing breakout monitoring, quarterly US statement presentation, peer comparison, rotation tracking, health disclosure and the reachable Apply action. See [implementation and deployment checklist](docs/UNIFIED_CONSOLE.md) and [ADR-014](docs/architecture/ADR-014-unified-console.md).

Primary review covers source completeness, tenant-scoped API access and optimistic concurrency, separation of daily observations from last-opening baselines, failed-data preservation, quarterly/annual navigation and source/null integrity. Browser regressions detected duplicate sibling React keys for the financial header/peer section when switching symbols; the peer key now has its own prefix. Tests also cover short viewports and the fixed Apply footer. New list storage does not replace existing chart IndexedDB. Independent review and physical Safari UAT are not claimed.

Supabase migration/service activation, true-account cross-device verification and real notifications remain pending. No live database writes or notifications were performed. This branch is for PR review and must not be merged automatically. The final verification record is maintained in UNIFIED_CONSOLE.md.

## Historical review: SEC bootstrap and Taiwan public verification (2026-10-08)

**Status: engineering, deployment, and public verification complete; physical-device UAT and independent review remain pending.** Commit [3feb6337aeab4e686c0f61e259bece7250be3d40](https://github.com/wudn9922/lightweight-drawing-lab/commit/3feb6337aeab4e686c0f61e259bece7250be3d40) completed Actions run [37785146220](https://github.com/wudn9922/lightweight-drawing-lab/actions/runs/37785146220) at 2026-10-08T13:36:11Z. TLS HTTP verification passed at 13:38:04.608649+00:00; public iPhone WebKit passed at 13:37:56.193Z. Evidence: [HTTP](docs/taiwan-financial-live-http.json), [browser](docs/taiwan-financial-live-browser.json). All 16 seeded SEC packs are publicly validated; NVO/QQQ/SPY/TSM remain unavailable after SEC 403/cooldown, with no fresh runner data claimed. The latest hosted 26-symbol market refresh reports 20 available, 2 partial (`0050.TW` lacks 1W/1M; AMZN 1M was omitted after source quote agreement failed), and 4 retained-stale (`NVO`, `XOM`, `SPY`, `TSM`). Retained market packs keep their original observation dates and are not current-quote claims. XOM's market-pack status is separate from its SEC seed (two quarterly, zero annual facts).

Primary accepted and closed LIVE-DOC-01/02: the older picker deployment is now identified as historical in README, and the latest hosted market-refresh counts and retained-stale limits are stated separately from the earlier local snapshot check and SEC seed statuses.

The versioned seed set under `data/financial-snapshots/` has 16 normalized packs: AAPL, MSFT, NVDA, TSLA, AMD, META, GOOGL, AMZN, SMCI, NFLX, JPM, WMT, XOM, AVGO, PLTR, and MU. Four other allowlist entries may remain unavailable. XOM uses current CIK `0002115436` and has two quarterly, zero annual facts. Seed data is used only when cache is missing/invalid or has strictly older `fetchedAt`; all original timestamps, nulls, and audit metadata are preserved. Aged cache is marked stale, refresh is attempted after 24 hours, and failed refresh retains valid data. Seed-write errors are isolated by issuer. Local mocked-403 proof: 16 seed-backed `fresh`, NVO/QQQ/SPY/TSM unavailable, four SEC calls, seed timestamps unchanged. No User-Agent/IP rotation or proxy workaround is used.

Latest checks: 225 unit tests across 29 files, lint, typecheck, normal/Pages builds, targeted collector/provider unit suite 18, normal browser 126 passed / 10 original skips, and Pages browser 32/32 passed. Combined browser result is 158 passed / 10 original skips. Source review covered 269 files. HTTP validation passed every asset byte comparison, font license, and all 16 pack schemas/audits/sources/nulls/original timestamps. Public iPhone WebKit passed with zero API/runtime errors: TWD/native Taiwan weekly/monthly values; AAPL quarterly and annual Revenue audit UI; three timeframe-owned locked SMAs and a future horizontal drawing across persistence/reload/export v4. Raw Revenue and derived FCF provenance passed HTTP pack validation; WebKit did not assert FCF UI. Root inspected public screenshots; chart values including 2550/2600 and date labels appeared coherent. BOOT-01/02 are accepted and closed. Next: open the existing [Atlas public URL](https://wudn9922.github.io/lightweight-drawing-lab/) and try Financials and Taiwan flows; reopen if cached, but do not clear site data. Gemini/Claude review and physical-device UAT remain pending.

## Completed review: drawing picker and ATR stroke defaults (2026-10-08)

Status: **Implementation, local verification, deployment and remote browser verification complete; independent review and physical-device UAT pending.** Source commit [0e4317a108fb9e6acc4b688355d2c55ac7dbaaf1](https://github.com/wudn9922/lightweight-drawing-lab/commit/0e4317a108fb9e6acc4b688355d2c55ac7dbaaf1) was published non-force to `main` with 217 reviewed tree entries (45 changed files). [Actions run 37741318516](https://github.com/wudn9922/lightweight-drawing-lab/actions/runs/37741318516) succeeded with build and deployment at 2026-10-08T07:08:24Z. TLS-verified HTTP asset/hash checks match the tested Pages build; see [HTTP evidence](docs/picker-atr-live-http.json). The public iPhone WebKit smoke passed at 2026-10-08T07:09:15.433Z; see [browser evidence](docs/picker-atr-live-browser.json).

Frozen implementation removes the left rail in favor of a 44×44px outside-plot toolbar launcher with an icon and “繪圖”, plus a categorized modal for all ten tools. At widths up to 1099px, the duplicate delayed-snapshot CTA is hidden and the provider selector remains visible. Existing Select/Pan, magnet, history, zoom, future-area and reset actions remain available. Price-axis minimum width is 40px. New drawings and SMA/EMA use Wilder ATR(14) × 0.02 in price space, converted through public price-scale coordinates; legacy/custom widths and locks remain fixed, pixel fallback is retained, and Volume remains pixel-based. IndexedDB/settings v4 carries optional `widthMode`; market snapshot schema stays v3. See [ADR-012](docs/architecture/ADR-012-drawing-picker-and-atr-strokes.md) and [the verification checkpoint](docs/DRAWING_PICKER_ATR_VERIFICATION.md).

Primary accepted and fixed P2-PICKER-01–05: pointer tracking cleanup, Volume 2px default restoration, owned modal/gesture Escape handling, bounded category scrolling in short landscape, and cancel-tool-before-fullscreen-exit ordering. Sol's read-only review confirmed all five closed. The price-domain interpretation is frozen by primary; no user clarification blocks implementation.

Current checks: clean `npm ci`, 178 unit tests across 23 files, lint, typecheck, normal and Pages builds PASS. Latest normal output is `index-BboRNSm3.js`, Pages output is `index-CgkbpnRO.js`, and CSS is `index-C_ebhjyC.css`. Targeted picker browsers passed 24/24 across all four profiles in 1.9 minutes. The first full 132-case run stopped on stale exact Width selectors after SMA24/EMA56 accessible names changed. The second full run was interrupted by a mobile UAT assertion expecting always-visible Zoom buttons from the removed rail; runner 79856 exited 130. Primary accepted a test-only branch that checks desktop's 44px external geometry and mobile's picker-scoped 44px controls outside chart DOM, dismissal, hidden-when-closed state and stable chart height. Numeric volume/legend/reload assertions and all skips are retained; no product regression or source change is claimed. Focused all-profile mobile-uat and v1-journey coverage passed 20 cases across four profiles in 3.0 minutes; Sol accepted the adapted tests without weakening coverage. Final normal browser gate: 122 passed / 10 original expected skips / 0 failed in 12.0 minutes (`/tmp/atlas-picker-browser-final2.log`, session 3541, exit 0). Final Pages browser gate: 20 passed / 0 failed in 1.7 minutes (`/tmp/atlas-picker-pages-browser-final.log`, session 24739, exit 0). Combined: 142 passed / 10 original expected skips / 0 failed across all four profiles. TLS-verified HTTP assets match the tested build. The public iPhone WebKit smoke passed at 2026-10-08T07:09:15.433Z: six categories/ten tools, ATR settings and IDB reload/export v4, SMCI/NFLX delayed quote and 1D/1W/1M alignment, locked MA and monthly-future drawing reload, symbol/timeframe ownership, zero API requests and runtime errors. Root visually reviewed fresh 44px mobile chart/picker screenshots and marked PASS. Evidence: [HTTP](docs/picker-atr-live-http.json) and [browser](docs/picker-atr-live-browser.json). Independent Gemini/Claude review and physical iPhone/iPad UAT remain pending.

Next: the user opens the same public URL and tries the categorized Drawing Tools picker, ATR stroke settings/defaults, and compact mobile controls. Existing saved widths/settings are not forced to ATR; choose ATR in a drawing or SMA/EMA setting to try it on an existing item. Close old tabs and reopen if cached; do not clear site data. Independent Gemini/Claude review and physical iPhone/iPad UAT remain pending. No V2 work is authorized.

## Completed review: current-period quote consistency correction (2026-10-08)

Status: **Current-price extension implementation and verification 100% complete.** Primary triage and Sol read-only review closed P1-MONTH-01, P1-SCOPE-02, P1-CURRENT-03, and P2-CURRENT-04. Corrected source commit [ee10f6743e92de8cb1eb9bf994ce26235eb3eac0](https://github.com/wudn9922/lightweight-drawing-lab/commit/ee10f6743e92de8cb1eb9bf994ce26235eb3eac0) was published without force to `main` (205 files); [Actions run 37711284860](https://github.com/wudn9922/lightweight-drawing-lab/actions/runs/37711284860) succeeded and deployed it. TLS HTTP asset/hash verification passed; the iPhone WebKit profile passed at 2026-10-08T01:18:28.720Z. Records are [here](docs/timeframe-price-live-http.json) and [here](docs/timeframe-price-live-browser.json). Quote-to-current-bar checks and the listed app journeys passed. Physical-device UAT and independent Gemini/Claude review remain pending; automated WebKit is not physical Safari. Do not start V2.

P1-CURRENT-03: the previous live SMCI quote was $44.94 as of 2026-10-07 20:00 UTC, while native current 1M remained at $43.46 from 2026-10-06. The accepted source fix heals only a validated missing latest daily close from matching metadata, requires fresh daily date/close agreement, and rebuilds only current 1W/1M buckets from validated daily OHLCV. It preserves native history and records provenance. Schema v3 rejects latest 1D and current 1W/1M quote/date/bucket mismatches; failed period guards omit that interval, while a missing/inconsistent fresh daily result preserves the prior whole snapshot. Sol's read-only review closed this source finding.

P2-CURRENT-04: primary accepted and fixed the stale cached-daily race. A fresh native period response triggers a single 1D10y retry only when the helper identifies older cached daily metadata; the same timeout signal is retained, raw cache is replaced, and unrelated helper failures do not retry. The focused proxy middleware regression passes.

Local gates: clean `npm ci`, 167 tests across 20 files, lint, typecheck, normal and Pages builds all PASS. Normal browsers: 98 passed / 10 original expected skips / 0 failed (12.2 minutes). Pages browsers: 20 passed / 0 failed (2.1 minutes). Combined: 118 passed / 10 expected skips / 0 failed. All 20 local schema-v3 packs have all seven supported timeframes. Refreshed SMCI daily/1W/1M close is $44.94, with volumes 90,284,251 (1W) and 161,285,951 (1M); refreshed NFLX close is $69.70, with volumes 102,053,115 (1W) and 182,309,915 (1M). These are refresh observations, not fixed future prices. Normal and Pages entry assets are `index-DV6Ur9iz.js` and `index-B36DL1MA.js`; chart/storage chunks are unchanged. The first four Pages failures were test-only: an older filtered NFLX monthly fixture omitted October 1/2. The fixture builder now uses actual current daily/weekly/monthly captures and provenance; assertions were preserved and no product guard was loosened.

Live smoke at 2026-10-08T01:18:28.720Z loaded same-origin delayed Yahoo snapshots. SMCI quote $44.94 and NFLX $69.70, as of 2026-10-07 20:00 UTC, matched the latest 1D/1W/1M close. Current period OHLCV, including weekly/monthly volume sums, is recorded in the browser evidence. The smoke also passed timeframe-specific SMA and drawing isolation, locked MA reload, monthly-future drawing locked reload, and settings export v3, with zero API requests or runtime errors. HTTP asset hashes matched the tested production build. The private smoke harness was corrected to capture the persisted expected snapshot after locking and keep gestures inside the plot; these were harness-only adjustments, and application source did not change after the passing gates.

Next: user opens the existing [public site](https://wudn9922.github.io/lightweight-drawing-lab/), selects Yahoo delayed data for actual prices, and tries the intended flows. Close old tabs and reopen them if the prior app version is cached; do not clear site data. Physical iPhone/iPad UAT and independent external review remain pending. Do not start V2.

# Atlas V1 independent review package

## Static SEC snapshot and Taiwan market review details (2026-10-08)

**Status: deployed and publicly verified with partial coverage.** Earlier Actions run 37764054644 had SEC company-ticker 403/cooldown and AAPL 404; the current deployment serves the 16 versioned seed packs. The four unseeded symbols remain unavailable after SEC 403/cooldown, without a fresh runner-data claim. Independent Gemini/Claude review and physical iPhone/iPad UAT remain pending; this package is not external sign-off.

### Frozen decisions

- SEC collection reuses the current `FinancialNormalizer` and preserves its quarter derivation, EPS rules, nulls, and raw/derived provenance. Normalized snapshot schema v1 is separate from settings/export v4.
- Generated output and status manifest under `public/financial-data/` are Git-ignored; normalized public seed packs under `data/financial-snapshots/` are intentionally versioned. A valid seed is used only when cache is missing/invalid or seed `fetchedAt` is strictly newer; timestamps, nulls, and raw/derived audit metadata remain intact. Aged cache is marked stale, refresh attempted after 24 hours, and prior valid packs retained on failure. Browser cache is bounded/disposable and validated.
- Per-symbol SEC outcomes are explicit (`fresh`, `retained`, `unavailable`, `unsupported`). A partial failure keeps any valid prior pack and must not block price deployment. The client uses the fixed truthful project identity; no User-Agent/IP rotation or proxy workaround is allowed for the observed SEC 403.
- Financial collection filters the mixed market-symbol list to its 20 US-profile tickers; Taiwan symbols are excluded from SEC requests and manifest. Keep six Taiwan market snapshots: `2330.TW`, `0050.TW`, `2317.TW`, `2454.TW`, `6488.TWO`, `8069.TWO`. A US-profile ticker/ETF without supported SEC companyfacts stays explicitly unsupported; preserve previous valid US packs.
- Use a committed schema-validated official TWSE/TPEx directory fallback, TWD, `Asia/Taipei`, and a 09:00–13:30 local session. Do not invent holiday data, Taiwan SEC facts, or a TSM ADR alias. Resolve ambiguous bare codes only with an explicit suffix.
- Yahoo's actual exact-13:30 Taiwan terminal-auction sample is a normalized explicit `sessionCloseObservations` entry, not an ordinary interval or fabricated bar. Research includes only validated marks as `CLOSED INSTANT` at `asOf >= timestamp`. Taiwan intraday counts may include this additional observation; preserve US calendar/count behavior.
- Advance the market Actions cache profile namespace; preserve the existing hourly weekday schedule. Refresh of the official Taiwan directory is optional and must retain its committed fallback on error. Database/settings/export v4 remains unchanged.
- Freeze the price-axis font/width design: use `Atlas Narrow Axis`, a 70%-horizontal-scale derivative of Barlow Condensed Regular under SIL Open Font License 1.1 ([OFL.txt](src/assets/fonts/OFL.txt)). Configure minimum width 0, 11px, and `minMove: 0.01`; trim redundant trailing zeroes only. No abbreviation, cropped/hidden labels, coarser rounding, or 8px text. Long numbers may expand naturally. This chart font also affects time-axis labels, while app UI font choices remain unchanged.
- Primary accepted P1-AXIS-06 is closed: the corrected font scales advances and outlines (SHA-256 `5e465e809833ef0fa73c5a65827e921c0e02aba1facc263d606838c1bd126d1f`); Sol passed all 694 glyph geometries, the integrated axis check passed all four profiles, and fresh measurement showed at least 30.8% width reduction for ordinary samples. Root inspected local and public screenshots; axis labels including 2550/2600 and dates appeared coherent. The earlier overlapping-font evidence is superseded. Local normal/Pages gates and public HTTP/WebKit verification pass; physical-device UAT remains pending.

### Final local verification

The latest local verification is 225 unit tests across 29 files, lint/typecheck, normal/Pages builds, targeted collector/provider unit suite 18, normal browser 126 passed / 10 original expected skips, and Pages 32/32 passed (3.3 minutes). Combined browser result: 158 passed / 10 skips. Source review covered 269 files. Public HTTP passed all asset byte comparisons and validated all 16 SEC packs; public iPhone WebKit passed as detailed above. Mocked SEC-403 collection left 16 seeds `fresh`, NVO/QQQ/SPY/TSM unavailable, made four SEC calls, and preserved timestamps. An earlier local market snapshot check recorded 25 available and `0050.TW` lacking 1W/1M. The latest hosted 26-symbol refresh reports 20 available, 2 partial (`0050.TW` lacks 1W/1M; AMZN 1M was omitted after source quote agreement failed), and 4 retained-stale (`NVO`, `XOM`, `SPY`, `TSM`). Original observation dates remain attached to retained packs; no current quote is inferred. The Taiwan directory contains 2,251 entries; the other five selected Taiwan symbols have all seven timeframes. XOM's market status is separate from its SEC seed, which has two quarterly and zero annual facts. FIN-01/02, TW-03/04, AXIS-06, and BOOT-01/02 are closed. Physical-device UAT and independent external review remain pending.

### Review map and test plan

Review `docs/architecture/ADR-013-static-fundamentals-and-taiwan.md`, `docs/TAIWAN_FINANCIAL_SNAPSHOT_VERIFICATION.md`, `.github/workflows/pages.yml`, `.gitignore`, `scripts/refresh-fundamentals.ts`, `scripts/refresh-symbols.ts`, `src/fundamentals/FinancialSnapshotSchema.ts`, `FinancialSnapshotProvider.ts`, `MarketProfile.ts`, `SymbolCatalog.ts`, and their focused tests. Confirm the collector's symbol-level retention/error summary does not hide whole-run infrastructure failures; verify the cache namespace/key paths, 24-hour freshness, same-origin fetch path and stale/offline labels. Check no raw SEC response reaches the browser, no financial values are fabricated, and no financial/ticker cache is exported with user settings.

Verify Taiwan canonical suffixes and ambiguity handling, six-symbol static limit, session/date behavior, currency display, closed/future bar boundaries, explicit validated `sessionCloseObservations` at 13:30, `CLOSED INSTANT` research inclusion only for `asOf >= timestamp`, and unchanged US semantics/counts. Inspect official-directory fallback preservation under refresh failure. For the corrected font, confirm advance and outline scaling match, integrated preload and service-worker/offline behavior, five-second startup fallback, no glyph overlap, full price labels, trailing-zero-only trimming, 11px axis size, and no company UI font change. Geometry review (694 glyphs), corrected four-profile integrated axis check, fresh ordinary-sample width measurement, and public chart raster inspection have passed. The next user step is to open the existing public URL and try the Financials and Taiwan flows; reopen if cached, but do not clear site data. Physical-device UAT and independent external review remain pending.

## iPhone screenshot UAT correction — 2026-10-07

## iPhone screenshot UAT correction — 2026-10-07

Scope: red/green volume and fixed full-window MA20, visible numerical SMA/EMA values, passive compact external legend, taller mobile chart, external rail zoom, app-shell fullscreen/CSS fallback. No model/schema/drawing engine/provider changes. Review source: ChartEngine, IndicatorEngine, Volume, App, useChartFocus, styles, IndicatorPanel, indicators-v1 tests and mobile-uat browser regressions. Official vendored Lightweight Charts skills and installed5.2.1 typings were used.

Sol6.1High planned and reviewed read-only; Luna6Max implemented frozen chart and UI tasks. Primary triage accepted: (1) existing Volume period1 must not accidentally create MA1—use fixedMA20 and retain schema; (2) preserve any-explicit-Volume suppression of legacy volume regardless visibility/scope; (3) blank series titles after relocating names/values to legend; (4) focused desktop Manage must open a sheet within the fullscreen root; (5) failed native exit retains a usable Exit control; (6) keep44px external band with bounded horizontal numeric scrolling, no new20×16 interactive help; (7) ordinary input Escape remains unhandled when no chart/modal/focus action is owned. Each implemented by primary or after explicit primary decision. Two initial desktop test failures were hidden-panel selector ambiguity; selectors now select visible controls and retain all assertions. Full regression then exposed selection-driven mobile status24→48 layout movement. Primary restored reserved48px mobile status independently of selection; original editing gate passed all3mobile/tablet profiles, and the new focus test asserts stable plot height after selection/lock. Subsequent gate found taller layout moved the Export toast over Lock controls; primary docked mobile notices above the plot and made text click-through while Dismiss remains interactive. Pressed timeframe is centered in its own scroller with bounded resize RAF/cleanup. Read-only Sol re-review found no remaining blocker. The final focused export/lock and focus gate passed8/8 all4profiles; Final full104-case gate94PASS/10originalexpectedSKIP/0FAIL; Pages8PASS, combined102PASS. Unit138/18files, clean ci/lint/normal+PagesbuildPASS. Source1426afc9 deployed in successful Actions37615088219; actualHTTPS/newasset hash comparisons and remoteiPhoneWK numericalvalues/MA20/lockreload/export/focus/PWA/backend-unavailable checksPASS, zeroAPIs/errors, TLSverificationenabled. docs/MOBILE_UAT_VERIFICATION.md and mobile-uat-live-*.json hold evidence. PhysicaldeviceUAT and independentexternalreviewremainpending.

Chart/indicator and final UI read-only review found no remaining implementation blocker. Gemini/Claude external review remains pending; this Sol review is not independent external sign-off. Physical Safari drawing feel/fullscreen browser chrome/PWA still requires real-device UAT. Validation results are recorded in docs/MOBILE_UAT_VERIFICATION.md and PROJECT_STATE.md after complete regression and deployment.

Status: **External Review Pending**. Gemini and Claude connector/reviewer tools are unavailable in this Codex Cloud task. No independent sign-off is claimed. This package can be pasted into Claude Web with the referenced source files. Execution agents implemented frozen specifications; every substantive finding below returned to the primary reasoning engineer for triage before fixes. This is internal engineering review, not an independent Gemini/Claude approval.

## Product and scope
Existing accepted Phase1/2 Atlas Research Terminal in /workspace, extended continuously to V1. One React/TypeScript/Vite Web/PWA, pinned Lightweight Charts5.2.1. No proprietary TradingView source/assets/AdvancedCharts, paid dependency, broker, real-money execution or V2 scope. Demo simulated; Yahoo unofficial delayed prototype; actual financials SEC EDGAR. Physical iPhone/iPad UAT remains pending.

## Read first
README.md, AGENTS.md, PROJECT_STATE.md, docs/architecture/ADR-001 through ADR-009. Baseline verification is archived in docs/VERIFICATION.md and docs/PHASE2_VERIFICATION.md; current V1 evidence will be in docs/V1_VERIFICATION.md. Do not treat earlier Phase1/2 counts as final V1 evidence.

## Drawing review
Files: src/drawing/DrawingModel.ts, DrawingStateMachine.ts, DrawingController.ts, DrawingPrimitive.ts, DrawingRenderer.ts, HitTester.ts, Movement.ts, MagnetEngine.ts, DrawingHistory.ts, Loupe.ts; src/tools/*.ts; ChartTransform.ts/TimeMapper.ts.

Same pointer ownership/RAF/history/persistence system for all ten tools. Trend/ray/rectangle/Fib/measurements have two Press→Drag→Release anchors, horizontal/vertical one, channel three. Anchors canonical timestamp/price; logical advisory across timeframe changes, pixels transient. Whitespace future area never fake OHLC. Body motion immutable drag-start snapshot. Magnet anchors only, never body/future. Selected unlocked handles use large invisible touch hitboxes. Locks rechecked at release/domain commit, locked drag native pan. Verify channel P3 and vertical-channel geometry, rectangle corner identity crossing, measurement timeframe remap vs elapsed wall time, clipping/HiDPI/styles/Fib hidden levels, loupe precision and restore paths. Renderer remains outside React; no pointermove setState or per-frame storage writes.

## Indicators/storage review
Files: src/indicators/*, src/storage/schema.ts/IndexedDBStore.ts, src/app/AppStore.ts, IndicatorPanel.tsx, DrawingSettings.tsx, WorkspaceSettings.tsx.

SMA, SMA-seeded EMA, actual Volume id-based and symbol-owned. Lock only visibility/unlock changes. Presets copy nested state and assign fresh IDs/symbols. Legacy Volume overlay persists for old symbols; explicit Volume takes control and removal must not resurrect the legacy overlay. DB2 upgrades old app/symbol records in a versionchange transaction; invalid migration aborts without erase. Export2 awaits queued writes and refuses storage failure; legacy1 import is validated then upgraded, unknown/invalid data rejected before one replacement transaction. Review orphan drawing alerts, duplicate IDs, symbol ownership, invalid levels/styles, and queued-save failure behavior.

## SEC/fundamentals review
Files: src/fundamentals/*; tests/fundamentals.test.ts, sec-client.test.ts, sec-provider.test.ts, sec-backend.test.ts, sec-expanded.test.ts; tests/fixtures/sec/*.json and both provenance files; docs/SEC_V1_VALIDATION.md.

Fixed official hosts, general ticker→CIK resolution/cache, truthful SEC User-Agent, throttle/dedup/cache/cooldown. Exact numeric/digit-string CIK validation normalized behind provider. Explicit US-GAAP concept priorities/unit/kind; null missing values. Conservative fiscal calendars and standalone-quarter extraction. Q2=H1−Q1, Q3=9M−H1, Q4=FY−9M only matching concept/unit/start/priorend and compatible filing vintage. Never subtract cumulative EPS. Audit raw inputs and derived formula/accessions/dates/units. CapEx positive outflow; FCF=OCF−CapEx only aligned sources. YoY/QoQ fiscal keys, zero denominator N/A. Scrutinize restatements/comparative facts, same-filing conflicts, stub years and unsupported custom/IFRS concepts.

JPM uses explicit RevenuesNetOfInterestExpense fallback, no overlapping interest aggregation. Seven issuer patterns: AAPL/MSFT/NVDA/TSLA/JPM/WMT/XOM. Official current XOM maps to CIK2115436 holding entity with limited actual facts; historical CIK34088 Exxon sample is clearly separate and never a resolver override. UI issuerName/CIK/audit identifies source. Filing markers use actual SEC filed dates and say SEC Filing, never assumed earnings timestamp.

## Backtest/signals correctness review
Files: src/strategy/*, tests/strategy.test.ts, BacktestPanel.tsx, ADR-006.

MA cross and price cross configured SMA/EMA. Caller explicitly supplies closed bars using MarketTiming scheduled session ends; current forming bars excluded. Signals compare warmed-up prior/current closed values; execution at NEXT available bar OPEN only. No next bar means no fill. Verify SMA-seeded EMA/prefix invariance, no-lookahead, gap fills, equality crossings, costs, short account cash/proceeds, marked open positions and metrics.

Single position sized100% current equity, entry reserves fees; no leverage. Zero default fees/slippage explicit, optional bps adverse fills and commissions on executed notional. Closed trades separate from still-open unrealized PnL; total return/drawdown marked equity, no fake forced liquidation. Short insolvency preserves actual nonpositive equity/open position, truncates subsequent simulation, states no broker margin model. PF uses net winning/loss trade PnL; null when no losses. Prototype data/corporate adjustment accuracy not certified; no real execution claim.

## Alerts/events/cache review
Files: src/alerts/AlertEngine.ts, AlertPanel.tsx, App.tsx, src/events/FilingEvents.ts, ChartEngine.ts, src/market-data/*, tests/alerts.test.ts/market-v1.test.ts/events.test.ts.

Local definitions enabled/disabled/deleted, symbol/timeframe scoped. Selected chart only, foreground app, one-minute normalized provider refresh. Initial history baseline suppresses retrospective spam, bar high-water mark dedupes, opposite condition re-arms. Re-enabling resets baseline. Drawing move resolves current price/reset; deletion invalidates/disables. Alert refresh never cancels chart gestures or resets backtest. No background/browser-closed/push claim. Review stale/cached closed bars and MA warmup semantics.

Provider capability controls timeframes; Demo7, Yahoo6 direct intervals (4H unavailable). Cache key provider/symbol/timeframe/range/kind, TTL, cloned results, dedup, bounded IndexedDB. Corruption/symbol mismatch/AbortError never falls back to stale; genuine unavailable network may return explicitly STALE CACHE. Offline missing data unavailable. Yahoo splits/dividends come from actual validated records; split numerator/denominator retained, unknown currency not guessed. No polling all watchlist quotes or paid feeds.

## Mobile/performance/security
Single chart stays primary. Phone sheets; iPad contextual side panel leaves chart interactive. Pointer capture/touch-action prevent page scroll. Controls44CSSpx with keyboard focus/form labels, no essential hover-only action. Escape/Delete/undo/redo skip input fields. Unified market/SEC/storage/import/strategy errors keep chart intact, opt-in Debug off by default. PWA production shell/offline local settings/Demo; no API caches pretending real-time. Native wrapper same Web assets/config/runbook, no signing claim.

Stress target2500bars,8mixedindicators,100MIXEDdrawings across tools, pan/zoom/crosshair/edit without runtime errors. Any RAF gap evidence is headless scheduling, not physical FPS, GPU/paint rate or finger latency. Physical-device drawing feel/loupe/touch/pinch/scroll/PWAinstall/safeareas/longsessions remain user UAT.

## Primary triage log (accepted fixes)
- 4H Demo history had insufficient bars: bounded generation now retains2500 real scheduled simulated slots without future OHLC; initial slow generation replaced with bounded weekday/session work.
- Vertical one-anchor renderer incorrectly required P2: exempted with renderer regression.
- Vertical body snapshot preserved time but drifted stored price: price delta forcedzero for vertical movement.
- Same-x channel baseline: horizontal width retained for a vertical channel; collapsed point finite.
- Fib custom hidden-level style defaults could reject new standard Fib: filtered defaults to standard levels, instance arrays copied.
- Backtest callback changed each parent render and reset output: stable callback.
- Arbitrary execution arithmetic could become non-finite: validation/overflow errors, commission bound, symbol normalization, deterministic tests.
- Numeric-string SEC CIK rejected matching identity: exact digit-string numeric validation/normalization, mismatch regression.
- JPM quarterly revenue missing despite actual bank-total concept: explicit mapped fallback after generic concepts.
- DB migration abort emitted unhandled tx.done rejection: completion promise observed while open/migration still fails safely; original database retained.
- Explicit Volume removal revived legacy overlay: symbol-owned compatibility flag prevents resurrection.
- Alert timer originally replaced chart dataset/backtest each minute: independent evaluation refresh, snapshot chart/manual refresh.
- Marker date alignment initially scanned all bars per event: bounded binary search on UTC calendar day.
- Drawing visibility was recoverable only via selection/settings: direct list Eye control added.

## Rejected / deliberately constrained
No current-XOM substitution to historical CIK, no guessed bank revenue sum, no cumulative EPS subtraction, no unsafe quarterly derivation, no fake future bars/events, no private chart API, no native Linux signing claim, no background local alerts, no physicalSafari equivalence from Playwright.

## Reviewer response format
Finding ID/severity/file/line/reproduction/evidence/proposed fix. Reviewer must NOT edit code. Primary will mark ACCEPT/REJECT with rationale; accepted changes get tests and rerun relevant/full gates. External reviewer sign-off must be recorded separately from this internal triage log.

## Browser integration triage (primary accepted, 2026-10-06)
- Mobile V1 selected-toolbar overlay blocked the existing locked Rectangle/Fib/Trend body-pan journeys after metadata/layout additions. Keep controls outside the plot in a stable-height status strip; preserve native pan and all old assertions. No pointer-system fork.
- WebKit datalist consumed ticker Enter without form submission, breaking symbol isolation journeys. Explicit input Enter normalizes/submits the current value while keeping form submission fallback. Original symbol tests rerun.
- Original baseline run intentionally stopped after diagnoses; failed gate is not claimed passing. Final four-project rerun will be recorded in V1_VERIFICATION.

- Primary accepted V1 mixed-object browser finding: DrawingPanel assumed every nonhorizontal object had P2 and crashed on one-anchor Vertical Line. List summary now checks actual anchor count and displays vertical date; mixed-tool list/regression rerun required.
- Cache browser test initially selected Demo rather than Yahoo metadata by omitting provider identity from its IndexedDB query. Accepted test-only identity filter; provider cache keys already distinguish both. Alert foreground/stale fallback browser tests passed before full rerun.
- Primary accepted finite strategy-ratio/aggregate overflow finding from internal execution-agent inspection: checked guards reject nonfinite ratios/sums, with executed extreme OHLC regressions. Marker persistence after closing research panel deliberately retained for chart inspection (not an orphan-symbol behavior).

- Primary accepted latent handler-restoration bug proved by stricter locked-channel pan regression: LWC 5.2.1 chart.options() returns a live options object, so disabling gestures mutated the saved restoration reference. Capture scroll/scale options by value before applying false. Release pointer capture with the actual up pointer ID after state-machine end. Existing lock-pan tests are strengthened to compare an already-defined range, preventing a first saved range from masquerading as movement. This is a Phase 1 hot-path fix required by V1, not a replacement pointer engine.
- V1 test helper incorrectly required an app record when only symbol indicators had been committed; default workspace legitimately has no app record yet. Read symbol records directly and await app record only when a workspace-setting commit is exercised. No product storage behavior change.

- Primary accepted a native Touch Event ownership bug after real CDP touch evidence: a drawing long press reached LWC's parallel Touch Event listener and entered crosshair tracking; the next locked-body drag then moved crosshair instead of panning, despite restored scroll options. The existing DrawingController now suppresses compatibility touch events only for owned drawing cycles through touchend; secondary touch cancels drawing and delegates native pinch. Geometry still uses Pointer Events and one RAF. The regression deliberately holds placement beyond the native long-press threshold and compares actual saved pan ranges. Temporary diagnostic reads of the installed open-source library were removed; production uses no private chart API.
- Primary accepted native CSS inset compatibility: use Capacitor's injected --safe-area-inset-* variables with standard env fallbacks. Core 8.5.2 injects zero when older Android WebView is already padded, so no duplicate inset is introduced; physical native edge-to-edge UAT remains pending.

## Browser evidence limits
Mobile Chromium drawing/pinch regressions dispatch real browser Touch Events through CDP. WebKit runs the iPhone/iPad device viewports and native mouse pointer capture with touch-modality overrides for drawing hitboxes/loupe; Playwright does not provide the equivalent CDP multi-touch path there. Those passing WebKit cases establish browser/layout/state behavior, not physical Safari finger latency, pinch feel or device FPS. Actual iPhone/iPad touch UAT remains mandatory before a device-quality sign-off.

## Final executed acceptance evidence
Clean root npmci PASS, unit135/135 across17files PASS, lint PASS, TypeScript/productionbuild PASS. Full88browsercases:78PASS,10expectedSKIP,0unexpectedFAIL,0flaky (desktop21/1, MobileChromium19/3, iPadWebKit19/3, iPhoneWebKit19/3). All core old/new journeys enabled. Skips only touch-only desktop and controlled desktop stress on otherprojects. Mixed2500/8/100all10tools plus101stcreate/edit/delete,pan/zoom/crosshair had zero runtime errors;89headlessRAF gapsmedian16.7p9516.8msare scheduling only. Nativeisolatedci/config/types/build-webPASS; finalnormalWebPWA buildrestored. ActualSEC7company/liveandlatestcompiledbackend4company audit smoke; YahooAAPL5m/1H/1D HTTP200. See docs/V1_VERIFICATION.md, v1-browser-summary.json, v1-performance-measurement.json, SEC_V1_VALIDATION.md and v1-live-*.json. No unfinished V1Cloud milestone or failing gate.

A source-only review archive is available at scratch/atlas-v1-review-source.zip. It includes code/tests/official test fixtures/ADRs/lockfiles/nativeconfig and this package, without node_modules, dist, credentials or local browser data. External reviewers should inspect the source as well as this narrative, return findings without editing, and avoid treating the passing suite as proof of universal SEC or real-device correctness.

## Authorized GitHub Pages hosting review — 2026-10-07

GPT-6.1 Sol High planned and independently read source without edits; GPT-6 Luna Max implemented frozen hosting-only changes. This is internal model engineering review, not external Gemini/Claude sign-off. Primary triage:

- ACCEPT HOST-01: remove unplanned Yahoo-backup rejection; preserve existing atomic import/provider preference, then explicit unavailable/manualDemo.
- REJECT HOST-02 recommendation to retain staticYahoo cachewrapper: backendabsence must remain explicit even iforiginhasoldcache; normalYahoo/Democache unchanged.
- ACCEPT HOST-03: exclude generateddist-pages fromESLint afterartifactbuild.

Reviewfiles: Vite/base/buildscript/workflow;HTMLlinks/mainregistration/nativeguard;manifest/scopedSWcacheandAPIfilters;staticprovider/UIguards;newPagesconfig/tests/ADR010/README. No chart/drawing/storage-model changes. Source snapshot comparison confirmshostingboundaries.

Historical intermediate gate evidence (superseded by the final results below): npmci;136unit/18files;lint;normal+Pagesbuild;8/8Pagesproductionbrowsercases coveringallfourprofiles, scopedcachecleanup/manifesticons, touchdrawing/locks/MAisolation/reload, portableYahoobackup/manualDemo, zeroAPIrequests, offlineDemo+SMA. Offlinecase specificallyrestoresSMA; onlinecase proveslocked-drawingreload. At that intermediate checkpoint the full normal regression and deployment were pending; final regression has since passed and publication is externally blocked as documented below. Do notclaim physicalSafari or externalreview.

PagescannotexecuteNodeYahoo/SECbackends; UIstatesunavailable, nofabricatedfinancials. No credentials inpublicationallowlist. GitHubPages administrationscopes mayrequireuseraccount action; sourcecommit successalone isnotlivewebsiteproof. IndexedDBoriginsharingbetweenprojectsdocumented; schema intentionallyunchanged.

Final hosting gate evidence: cleannpmci/136unit/lint/normal+Pagesbuild PASS; existingnormalV1browser78PASS/10expectedSKIP/0FAIL (8.1min); Pages8PASS/0FAIL (40.3sec), allfourprofiles. No Phase1/2/V1 regression. Publication remains a separate unverified step until actual HTTPS checks.

Historical authorization blocker (resolved by user authorization): publication attempts were BLOCKED: GitHubCLIcontentsPUT andconnectorcreate_file403; PagesPOST403; no commits/branches created; publicHTTPSsite404. Verified account/installation mismatch: authenticatedwudn9922, connectorinstallationonsaku0827/fast-launch-api only. Usermustauthorizetargetrepository. ThisisexternalGitHubauthorization, nottest/implementationfailure orauto-approvalreview rejection. No credentials inspected, exposed orbundled; no unauthorisedidentity/networkworkaround.

Primary ACCEPT HOST-04 documentation cleanup: mark intermediate pending-regression notes historical and put current external blocker/next action at top of PROJECT_STATE. Final Sol read-only review found no implementation blocker; actual owner authorization and HTTPS deployment remain external pending.

Source publication retry: userauthorizedwudn9922installation168757214;172files committedmain5f87026. HostedActionsci/unit136/lint/PagesbuildPASS; configurePagesonlyFAILbecause site notenabled. CurrentAppstillcannotcreatePages(403; missingadministration/pages). OwnerSourceGitHubActionssetting isnecessary externalsetup, supportedbyofficialconfigure-pagesactiondescription. No code/testfailure andnosecret/PATworkaround.

Primary ACCEPT HOST-05: update currentpublication summary withauthorizedinstallation/sourcecommit; markearlier no-commit/no-authorization paragraphs historical. Currentblocker isownerPagesenablement only; sourcecommit andhostedchecks succeeded.

## Live hosting completion

OwnerenabledPagesSourceworkflow; run37596025627 build+deploySUCCESS. HTML/allassets200 andremoteiPhoneWebKitDemo/SMAlockreload/PWAscope/staticSEC/noAPIs/noerrorsPASS withTLSverificationenabled. Evidence docs/pages-live-http.json/pages-live-browser-smoke.json. PhysicalSafariUATpending. RemoteCloudChromiumblockedbyproxyCAtrust; globalNSSCAmodificationwasrejectedbyautomaticreview duefuturetrustboundary andnotexecuted. No insecureTLSbypass. Alllocal136unit/86browserPASS+10expectedSKIP/lint/buildremainvalid; onlydocs/evidencechangeafterpublication. No V2featurework.

Primary ACCEPT HOST-06: GPT-6.1 Sol High finalread-onlyaudit confirmed liveHTTP/WebKitproof andaccurateCloudChromeBLOCKEDstatus; GPT-6 Luna Max relabeledthe earlierunqualifiedPublicationheading ashistorical. No applicationcodechange. Latestdocs/evidence deploymentrun37596875057 build/deploySUCCESS beforethis finalheading-onlycleanup.


## SEC material restated comparatives — PR #153 share-basis/Q4 revision (2026-10-22)

Merged latest main 71bcd1cacd0169286d8353e7e2dfa610c6eff57e into the original codex/sec-restated-comparatives-20261022 branch using merge commit d12e510b6fe82e39ae0b7daa444f0bb2bd25ac1b. The sole conflict was this review package; both sides were retained. No rebase, force-push, PR merge or data apply.

Only a later annual filing with a strictly greater than 2% difference against a current non-per-share income field may switch a period. EPS and dilutedShares cannot trigger switching. Per-share-only switches drop from 379 to zero. Existing per-row split/ADR conversion remains, followed by a conservative integer-factor retention guard (1% relative tolerance; also checks income-adjusted implied share ratios). Suspected share-basis candidates retain all existing per-share fields, recorded as basis-unrestated and mixed-basis, without claiming a ratio alone proves a corporate action. The reported CAPR, GGAL, EJH and HAO examples all remain unchanged.

Missing filing fields retain their current value with existing flags preserved. When Q1–Q3 are not available on the switched annual filing's basis, the entire stored quarterly series, including Q4, remains unchanged; annual and quarterly period issues identify quarterly-as-reported and retain the reason preventing cross-basis derivation. Unapplied quarter candidates do not acquire restatement revisions. Complete coherent restated quarters still permit the unchanged numeric/share/sign/error acceptance gates. No existing Q4 EPS is set to null.

Final dry run: 4,967 US files, 4,960 reviewed and seven explicitly unsupported; 1,172 switched annual periods in 580 symbols (788 revenue/netIncome-triggered periods in 425 symbols); 2,151 changed values. All nulls, including Q4: zero. All 1,599 formerly nulled Q4 EPS cells are retained. Two Q4 cells change: KVHI FY2013 basic/diluted -0.02 to 0.36, directly reported by the same restating filing. There are 1,152 quarterly-as-reported fiscal years. AD FY2023/FY2024 revenue becomes 100,469,000 / 102,933,000, while both quarterly series and Q4 EPS stay unchanged.

The feedback's 33-of-381 count cannot be reproduced literally from the pinned 8f0a8b8e report: it contains 382 annual diluted-EPS changes (376 have two non-null endpoints), and the named factors with relative error <=1% yield 25 cases. All 25 retain existing EPS. JSON shareBasisAudit includes every one of the 382 before/candidate/after outcomes and the exact formula; Markdown also lists a wider 58-case screen for rounding-sensitive review. This wider set is explicitly not proof of a split. No arbitrary list was relabelled as the requested 33 cases.

The full US snapshot was regenerated offline from the existing cache; after the final unapplied-quarter audit guard, all 18 files containing quarterly retention revisions were replayed, with unchanged numeric results. All 4,967 input hashes match the previous report and current files. All null/drift invariants pass. This revision sends zero SEC requests; original identified-UA, <=4 requests/second, first-403 stop and 12,000-request budget remain unchanged.

Reproduce the comparison audit by exporting the prior report first:

```bash
git show 8f0a8b8e:docs/report/sec-restated-comparatives.json > /tmp/sec-restatements-before-share-fix.json
python atlas/scripts/report_sec_restatements.py --prefer-latest-filing --offline --workers 4 --cache-dir /workspace/.cache/sec-restatement-cache --comparison-report /tmp/sec-restatements-before-share-fix.json
```

Final verification: python -m unittest discover -s tests — Ran 1493 tests in 186.294s, OK. All existing cases remain, with superseded null expectations updated to the new preservation policy; 23 focused restatement tests cover the AD example, coherent restated quarters, per-share-only rejection, share-factor retention/audits and switched-year quarterly-as-reported preservation. Main's new test dependencies (xlrd/PyYAML) were installed before the successful full rerun. Atlas: clean npm ci; 964 tests passed; lint and build passed. An initial frontend run during the report hit a 5-second fixture timeout; the unchanged full suite passed after the scan.

No financials data file, frozen Q4 answer set, missing-classification file, acceptance ledger or numeric acceptance gate was changed. Default-off selection remains unchanged; no CLI apply path exists. Independent review is unavailable; no independent sign-off is claimed. New-head CI is tracked in the PR description.

## 2026-10-22 public research extension — same-model self-review

User requested one-model continuous implementation and explicitly prohibited merging. No independent AI review was requested or claimed. See [the acceptance matrix](../docs/RESEARCH_ACCEPTANCE.md) and [source/method contract](../docs/RESEARCH_DATA.md). Primary self-review verified official category totals and CSV report dates, excluded today's volume from RVOL denominators, retained directional numerators/denominators and missing-state distinctions, rejected pre-separation institution categories instead of synthesizing zero, retained 649 newer report snapshots over older cache output, deduplicated SEC accessions across share-class aliases, persisted cooldown, and kept monthly/weekly data out of daily returns. The new chart dock state is transient and does not enter user settings/export schema; chart/indicator/drawing/LINE/authentication implementations were preserved. Local stock/drawing/timeframe regressions passed; final CI is reported by PR #152. Production has not been changed by this PR.

Official daily turnover follow-up: verified dated TWSE MI_INDEX and TPEx dailyQuotes responses; preserved raw market inputs with a 120-session cap. Institutional estimates use amount/shares only from the same official source, exclude incompatible closing-price bases, and still disclose market proxies rather than actual institutional cost. Cash-only enrichment preserves canonical OHLCV signals after cache eviction; tests compare it against full calculation. The full Python CI now checks out repository history required by legacy regression tests.

## PR #152 operations follow-up — same-model self-review

Accepted: recursive clock-insensitive writes; seven market archives with stable shared shape tables; range/200 transport and identity validation; preserve all 10,384 original records including US ticker TW. Run clocks remain in module indexes, SEC event receipt times rehydrate from its index. No chart/storage/auth boundaries changed.

Accepted: two source-timed schedules, market-selective volume, fresh Taiwan turnover artifact dependency, one non-force publish commit per run, collectors read-only without persisted credentials, checksum/path validation before overlay, main-only publication and research-code race guard. Missing SEC secret skips with no request and no snapshot change; fallback identity removed from the radar.

Measured payload 158,722,480 → 103,409,630 bytes, 10,389 → 12 files. Full real-data clock-only replay made no byte/mtime changes. Growth replay measured 1,909,836 bytes delta-packed; budget 2–4 MB/day packed, or roughly 23 MB/day before server packing, with documented source/backfill uncertainty. Existing PR history retained, no force push. No production run, merge, external AI or independent-review claim. Evidence and reproducible commands: `docs/RESEARCH_OPERATIONS.md`.

## 可畫線世界／題材圖表自我審查

以 main adfb6c7da 為基準另開 PR。重用 5.2.1 ChartEngine 與 Drawing Primitive；AppStore 初始化抽成共用 singleton，沒有新增資料庫或改登入，研究 namespace 與週期隔離。原物料／FX 真實日 OHLC；期貨明示 source-stitched front contract，FX 保持方向並排除無法通過 OHLC 邊界的來源資料。題材選參考 ETF／成分股，沒有假造等權組合高低價；其他題材統計／清單保留。

只新增 K 線永久 CSV，日期合併拒絕刪歷史；current metadata 與 JSON 視圖覆寫。白名單／checksum artifact handoff 延伸至 CSV；generated publisher records 將其保留 main。沒有操作正式開關、force main、合併或刪除既有資料。覆蓋、實際樣本、供應商限制、重現指令：docs/DRAWABLE_RESEARCH_CHARTS.md。同模型自我審查，沒有外部 AI。
# Task A data integrity review (2026-10-22)

Primary-engineer self-review; no independent sign-off. User scope: one PR, no merge.
See [data, source receipts and validation](../docs/DATA_INTEGRITY_TASK_A.md).
Reviewed acceptance/refetch/official fallback, permanent-row preservation, quarantine before
indicators and calendar aggregation (including offline cache), legitimate negative financial
net revenues, explicit-null merge precedence, same-date RS ranking and screener date scopes.
The known 7825 row remains stored and excluded; no unverified price was invented.


## Task B — reviewed SEC comparative apply (2026-10-23)

Primary implementer self-review; no independent human sign-off. Separate PR, do not merge.

- Apply pinned #153 report only: 580 symbols, 1,172 annual periods, 2,151 cells; zero nulls, zero lost flags. Every changed original retained in quality.revisions(kind=restated).
- Independent Git-tree verification compares all 6,947 financial files, retains alignment and EPS grades, proves exact old/new cell equality and all 9 Q4 answer/classification/ledger files byte-identical.
- 219 growth rows independently rebuilt; unrelated rows retained. NVDA metadata-only secEnd exposes FY2026 2026-01-25 beside unchanged 2026-01-31.
- Offline preflight rejects drift before any write; batch rolls back on write failure. SEC fetching is separate, identified and bounded; apply makes zero requests.
- SEC-focused: 39 passed, full financial-tree / growth / protected-file proof passed. Initial full Python at the Task A data baseline: 1,582 passed; after main research record updates: 1,584 run, one existing world snapshot/CSV consistency failure. Atlas clean npm ci, 985 tests / 84 files, typecheck, lint, production and Pages builds passed. Four new local desktop/mobile Chromium checks passed; first remote browser run: 230 passed / one desktop-inapplicable skip. Overall CI is not green because of the world input mismatch; no test was relaxed. Independent sec-write-proof CI runs regardless of that integration result.
- Evidence: docs/SEC_RESTATED_COMPARATIVES_APPLY.md and docs/report/sec-restated-comparatives-{apply,verification}.json.

Task B refresh regression: ordinary updates retain restatement flags, original revision history and secEnd; explicit reviewed SEC basis protects the five legacy-Yahoo-labelled annual rows from being reverted by Yahoo. No additional statement values were written.

## FY2021–FY2025 conservative Yahoo backfill (2026-10-23)

Primary implementer self-review; no independent human sign-off. Replacement for closed, unmerged #151;
new branch from main containing #164; do not merge. See [policy and replay](../docs/YAHOO_ANNUAL_BACKFILL.md).
Reviewed whole-period 2% veto across every overlapping field, zero/negative/unit handling, no EPS/shares,
null-only existing annual rows, preserved unknown flags/revisions, field provenance in notes/table/chart detail,
Yahoo/SEC/FinMind refresh retention, atomic batch rollback, and independent Git-tree + protected Q4 proof.

Shared provenance notes distinguish annual and quarterly field fills. The existing WebKit MA layout
regression assumed both desktop valuation and mobile tab elements existed while accepting either as
the shared row; it now waits for the toggle and measures each available sibling. The same-row and
zero-overflow assertions remain mandatory; no MA product behavior changed.

## Monthly MA, LINE trending stocks and single-symbol refresh (2026-10-27)

Primary-engineer self-review; no independent sign-off. User requested a PR without merging;
the follow-up changes MA cadence from the original two-month request to monthly.

- MA job runs on the first of each month at 02:17 UTC (10:17 Taipei), with manual dispatch and existing partial-failure retention intact. UI cadence text matches.
- The LINE report saves its ordered, at-most-five US trending symbols atomically after a successful push. Empty fetches preserve the last good report and its timestamps. The daily generated owner, ignored-output inventory, Pages assembly and legacy publication include this file. No recipient identifiers or message text are published.
- Screener and US markets read the same schema-validated JSON; loading/error/retry and aged-data states are explicit. Symbol buttons open the existing daily chart.
- Manual K-line refresh bypasses the selected symbol's normalized/raw/HTTP caches, validates results, keeps other symbols' caches, and protects refreshed entries against earlier in-flight writes. Weekly/monthly normalization still uses that symbol's daily rows. Failed refresh keeps the current chart; navigation cancels old refreshes. Existing drawing/indicator/view state is reused. The source remains Yahoo delayed or official static data.
- Verified clean `npm ci`, 1,315 Atlas tests (113 files, final full run with `--maxWorkers=1`), lint/typecheck, normal and screener Pages builds. Python: 2 trending-report tests, 24 LINE/screenshot regressions and 28 generated-storage tests. Generated-storage coverage proves the new report survives publication and Pages assembly. Initial concurrent full testing hit a five-second SEC fixture timeout; the isolated complete rerun passed without changing the test.
- Browser regression: 29 passed / 1 existing desktop-inapplicable skip across the new feature, MA recommendations, market-chart controls and workspace layout/symbol preferences on desktop Chromium, mobile Chromium and iPhone WebKit. The compact refresh button fixes the discovered phone-header height regression. WebKit's missing libraries were extracted into `/tmp`, checked with `ldd`/`ctypes`, then exercised with host validation disabled because `ldconfig` cannot discover the local libraries. This is headless evidence, not physical-device UAT.
- Read-only live smoke: the existing Supabase `market-chart` endpoint returned AAPL and 21 daily bars for `range=1mo`; no production function deployment, real LINE push or MA/data job was triggered. First production trending report appears after the next successful daily LINE report following merge.

## PR #186 requirement revision — US screener LINE group

Merged main/PR #185 with merge commit `dfab5672c`; both parents and both browser test lists are retained.
`index-volume.spec.ts` is byte-identical to main: the first three market cards remain index-volume,
breakout and breadth. Both standalone trending cards and their stylesheet are removed.

The US-only `LINE 熱門` group immediately follows the full-market chip. Its default order is the LINE
symbol order; each existing universe row retains its metrics, dates and profile, while absent symbols
remain explicit unmatched rows. The same screener rows, pills, sorting, filters and chart actions apply.
Saving uses the existing manual-watchlist format, retaining this set of symbols and the applied filters;
it does not accidentally save the whole US universe. File errors leave the chip visible with the required
missing-list message and retry. Fetch/send timestamps are shown, and stale status compares the fetched
Taipei day to the newest report date rather than a 36-hour wall-clock threshold.

Python changes only add the frontend symbol pattern as a skip-invalid validation before deduplication
and the five-symbol cap. Last-good retention, post-send saving, generated ownership and Pages publishing
remain unchanged. Local verification: clean npm ci; 1,322 Atlas unit tests; three trending Python tests,
24 existing LINE/screenshot tests and 28 generated-storage tests; the eight targeted desktop browser cases
passed. Phone/WebKit and the complete Atlas PR workflow are rerun for this revision; final CI results are
reported with the PR, without claiming independent review, deploying or merging.

Phone visual follow-up: prevent the fixed-group status tabs from shrinking under the LINE timestamp
and stale notices, and tighten the timestamp paragraph spacing. The group browser test checks that the
status-control container cannot clip its buttons. All 24 targeted browser cases passed on the preceding
revision; the same matrix and the full PR workflow are rerun on this layout follow-up.

## 導覽改版第一階段（main d59b07be4）

主要工程師自我審查，沒有宣稱獨立審核。使用者範圍為導覽與內容搬移，所有功能／控制／網址／資料都必須保留；沒有無法保留而被刪除的項目。

功能與舊網址對照、修改過的每個既有 spec、文件標題差異、390px／桌面截圖及 trace 說明見 docs/NAVIGATION_PHASE_ONE.md。MarketsPage、WorldPage、ThemesPage、ChartEngine、StorageNotice、ParameterConsole、main.py、SQL、Supabase、workflow 與市場資料沒有修改。清單與原有雲端／歷史邏輯共用原 ConsolePage，只調整 section 與導航目的地。

原 DEFAULT_PAGE、品牌連結、日期 chip、DataHealthPanel、RouteBoundary、lazy loading、chartVisited 及捲動邏輯保留。入口測試證明圖表／財務往返仍是同一 chart DOM；帳號／舊資料／LINE／PWA／清單整合斷言完整保留。先前桌面新測試使用 radio 的隱藏 input 點擊，已改用原可點擊 label，保留 checked 與重載後持久化斷言。

已執行 clean npm ci、npm test（1,505 通過）、lint、一般與 Pages build；完整 npm run test:site 的三瀏覽器結果、其失敗與修正記錄以 PR body 為準。不合併、不部署。

全量回歸發現 main 的 screener-universe-full.spec.ts 在原本收合的名單範圍說明中直接檢查內文。測試補上點擊既有按鈕的操作，原有內文、收合／展開、數量、篩選與虛擬列表斷言全部保留；產品的說明按鈕和展開行為未改。

## 後續授權：本益比篩選

本益比獨立 PR 以 main `087f4f113` 為基準；既有導覽改版及後續報價板、個股分頁、市場分類已在主線，不包含在本次差異中。

完整回歸發現 world-btc.spec.ts 在 BTC 保存來源切換時捲動卡片，會遇到 DOM 替換而偶發 element detached。原文字、OHLC、日曆、畫布、週K與零錯誤斷言全部保留；先等待原有來源日期／保存標示，再於 10 秒內重試對同一 locator 的捲動，進入畫面後才等待延遲載入圖表的 OHLC。WorldPage 與行情程式未改。修正後三平台 BTC 回歸另行重跑，精確結果記在 PR。

使用者要求繼續增加本益比選項。本次沿用原估值與篩選架構，新增可留白的上下限及快捷倍數；舊條件、導覽與網址全部保留。具體規則、資料缺漏處理及測試見 docs/SCREENER_PE_FILTER.md。市場檔只載入一次且涵蓋畫面外股票，來源失敗不會回傳未篩選結果；自選策略保留失敗前的比較基準。離線收集器只適配既有估值 JSON，未變更任何後端 API、SQL、權限、workflow 或市場資料檔。採主要工程師自我審查，沒有獨立簽核；實際測試數字記錄在 PR body。


## Atlas phone redesign — step 1 (tokens / shell)
Independent Claude visual sign-off and actual 390px compiled screenshots are pending; no independent approval is claimed.
No layout assertions were changed. Lint, build and responsive/browser checks remain to be confirmed by CI/reviewer before merge.

### Claude review 6857550965 — requested changes
Updated volume unit expectations (spec-driven); raised mobile tab labels to 12px without weakening the navigation test; synchronized five reference files and handoff; added numeric-role font rules for watchlist/market/stock/account; removed residual blue focus, brand gradient, old swatches and login splash colors. Price axis reverted to its proportional system face to protect chart plot width. Still requires independent main-vs-branch axis pixel measurement, 390px US-convention screenshot and WebKit verification.

### Claude CI review 6867292969
- Fixed actual mobile viewport regression: 52px phone top bar, 64px bottom bar, 44px header actions. Preserves compact futures fifth-card viewport; `mexc.spec.ts:661` stays unchanged.
- Spec-driven E2E updates: candle pixel RGB detection now matches `#FF5A5F` / `#2BC8A8`; phone watchlist heading expectation now matches the visible `自選` title. Handoff step 1 synchronized.
- Claude locally verified targeted compact and nav cases; this push has not independently rerun CI or WebKit. `workspace-refinements.spec.ts:6` reported as a pre-existing main failure by reviewer, not altered.

### Chart volume readouts (feat/chart-volume) — no independent review
- 量比(同時間) chip + ^TWII live-bar volume rebuilt from same-source 5m bars only when earlier sessions match the daily unit (`IntradayVolume.ts`); otherwise 「今日量：盤中來源未提供」. No Edge change.
- Verified: lint, build, related Vitest, `e2e-site/same-time-volume|live-quotes|market-calendar|research-modules` on mobile-chromium. WebKit not installable locally (download blocked); CI covers it.

### EPS on today's share basis (fix/eps-share-basis) — no independent review
- 還原 EPS (配股 + implied-share-confirmed splits, `epsBasis.ts`) is now the displayed EPS (cards, charts, table, peers, TW header P/E via `restatedPe.ts`); 公告 toggle keeps reported values; growth.json restates the official TW sources too.
- Verified: lint, build, related Vitest + Python unittest, `e2e-site/financials|financials-finmind|pe-river|eps-share-basis|stock-views|site|workspace-refinements|pr-a-extended-quotes` on mobile-chromium. WebKit not installable locally; CI covers it.

### Derived Q4 recompute + 減資彌補虧損 (fix/eps-q4-and-capital-reduction) — no independent review
- Derived Q4 across a Q3→annual share-basis change = restated annual − Σ restated Q1..Q3 (8422.TW Q4 2025 0.242, `epsBasis.ts`, mirrored in `build_growth.recompute_derived_q4`); loss-offset 減資 from FinMind `TaiwanStockCapitalReductionReferencePrice` restated like a reverse split, cash 減資 never. FinMind field values not verified live (API blocked in sandbox).

### 台股分割／面額變更 (fix/tw-split-events) — no independent review
- FinMind `TaiwanStockSplitPrice` / `TaiwanStockParValueChange` per stock → `twSplits`; applied as dated split events (TS `epsBasis.ts`, Python `build_growth.py` via `tw_splits.py`); without an event a clean near-integer implied-share step is inferred (11 TW files on main, 5904.TWO included). Field values not verified live (API blocked in sandbox).

- 選股成長率用 `gQ` 標示低信心 EPS 排除，手機可點成長率看來源及缺值明細。[390px WebKit 截圖（測試資料）](docs/screener-data-grade-390.png)
- 未獨立審查。測試比較有無 `gQ` 的篩選名單和排序，並逐欄核對 6,663 筆重建結果的既有資料。

## 2026-11-26 Conservative PE inertia
- 檢查連續財報期別與 EPS 口徑。依三期年增率外推，以標明日期的日 K 收盤估值。未獨立審查。[390px WebKit 截圖（測試資料）](docs/screenshots/conservative-pe-390.png)

## 2026-11-27 Warrant page
- 官方 W4 清單逐批查詢 MIS，跨批排序並標明完成度及過期報價。盤中實測 73285U 最佳賣價 1.38 → 1.39。未獨立審查。[390px WebKit 截圖（測試資料）](docs/screenshots/warrant-page-390.png)

## Taiwan P/E evidence and build-time restatement — no independent review
- Fixture-only checks and 390px WebKit evidence are delegated to PR CI; no production financial files were modified and no independent sign-off is claimed.

- P/E river output gate: validate both market candidates before writing accepted markets; offline fixture coverage, no independent review.

- Dual-scale breakout/breadth TimeChart: 390px WebKit screenshot via breakout-warning spec CI; no independent review.

- Wall Street news digest: offline fixtures and 390px WebKit screenshot in PR CI artifacts; no independent review.

- Market warning index overlays: close from completed index sessions, optional legacy schema, shared TimeChart log left axis; 390px WebKit evidence via index-volume spec CI, no independent review.

- MIS close regression: controlled expiry/close response gates, browser body-consumption barrier; original assertions retained. No product changes or independent review.
- Node scheduling model reproduced the race; checkout/Playwright unavailable in this Chat. Target repeat-each=20 and desktop/iPhone CI pending.

- Live US pre/post price: market-chart prepost=1 (1m/1d only, 20 s cache); chart polls 1m every 60 s only in NY extended windows while visible; snapshot fallback keeps the superseded rule. No independent review.
- First quote overlaps calendar loading, scheduled polls still wait; cold archive writes skip whole-store reads below capacity. No independent review.
- Listed daily foreign flows: default-off per-request owner authorization, TWSE issuer check, uncached FinMind net and independent holding series. Confirm personal-use rights before activation; no independent sign-off.
- 台股比較欄請複核定穎 1:1 延續、中傑每股盈餘附註及 firstUsable。獨立審查待完成。

第十九批：請核對分市場保留舊資料、台股同輪三切片、SEC 壞日期隔離、事件收據與上市備援來源。尚未獨立審查。

台股全年比對請複核累計值修訂鏈、次年比較欄與四季 EPS 的一致性。尚未獨立審查。

美股年季核對請複核歸母淨利、第四季附件及同份申報的年度與四季營收。尚未獨立審查。

美股 Q4 請複核同版 10-K 與九個月數、完整重編的優先順序及每日比對的例外範圍。尚未獨立審查。

美股年度與四季差異請複核申報證據、重編整季及比較欄位的使用範圍。尚未獨立審查。

美股重編 Q4 請複核跨申報日整組更新、受保護舊值與多次重編的保留條件。尚未獨立審查。

美台利息費用請複核原始列名、同一份申報的扣減或沖回方向、同年度差額留空和重匯保護。尚未獨立審查。

進場計算器改為小視窗，個股、持股詳細與 MEXC 現貨／合約共用一份；MEXC 簡略列顯示進場金額與保證金。
請核對 entrySizing 的做空、槓桿與加碼均價算式。獨立審查待完成。

內部人篩選新增「小公司」（ib:3，市值 20 億美元以下），排行註明人數與金額不代表後續漲幅。
請核對 insiderConditionStatus 對市值缺值回傳 null，以及沒有市值的名單會停用條件。獨立審查待完成。

內部人「小公司」條件（ib:3）再加上近半年漲 10% 以上；大公司回測無效，不提供。
請核對 insiderConditionStatus 對 r126 缺值回傳 null。獨立審查待完成。
