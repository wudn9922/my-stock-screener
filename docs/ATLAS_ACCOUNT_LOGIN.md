# Atlas 登入與帳號部署

## 帳號 key

Atlas 透過已驗證的登入取得帳號 key，清單、畫線、持股、授權與提醒都以同一個 key 查詢。資料庫沿用 `line_user_id` 欄位名稱，所有既有資料列保留原值。

| 帳號來源 | 帳號 key | LINE 通知對象 |
| --- | --- | --- |
| 原有 LINE 帳號 | 原本的 `U` 加 32 位小寫十六進位字元 | 同一個 LINE 使用者 |
| 以信箱建立的新帳號 | `E` 加 Supabase Auth UUID 去掉連字號後的 32 位字元 | 已連結的 LINE 使用者 |

`atlas_account_links` 將 Auth UUID 對應到 Atlas 帳號 key，也記錄可選的 LINE 通知對象。LINE ID 的唯一約束會拒絕同時連結兩個信箱。Edge Functions 以 service role 存取這張表。管理員的判定沿用 `DEFAULT_ADMIN_LINE_ID` 或正式環境的 `ADMIN_LINE_USER_ID`，並一律比對帳號 key。

## 登入與連結

1. 在瀏覽器或 PWA 輸入信箱，再輸入郵件中的六位數驗證碼。Supabase Auth 保存 session 並更新 access token。LINE 內建瀏覽器與 LIFF 繼續走原本的 LINE 登入，外部瀏覽器仍可選「使用 LINE 登入」。
2. 首次使用信箱時，已有 LINE 帳號的人選「連結 LINE」並完成 LINE 驗證。信箱登入會使用原有 `U` key 和相同保存模式，因此原來的瀏覽器資料空間和雲端資料直接可用。
3. 選「建立新帳號」會取得 `E` key。日後可在「我的」增加 LINE 通知對象，個人資料及授權繼續使用原來的 `E` key。
4. 在「我的」解除連結時，先取得並輸入新的信箱驗證碼。對 `E` 帳號只清除 LINE 通知對象。對 `U` 帳號會移除信箱登入關聯，原本的 LINE 登入、資料和 LINE 推播對象仍可使用。信箱再次登入時會回到首次選擇畫面。

管理員在「我的 → 管理員」輸入完整信箱或帳號 key，從結果選擇帳號，再調整儲存權限。只有驗證為管理員後，搜尋才可從 `atlas_account_links` 與 `auth.users` 取得對應信箱。尚未連結信箱的既有 LINE 帳號可以沿用手動填入 key 的方式授權。

## 按 PR 順序部署

### PR1 帳號身分與資料表

1. 正式庫已有儲存授權時，在 Supabase SQL Editor 執行 [atlas_account_links.sql](../supabase/manual/atlas_account_links.sql)。若是初始化新專案，先執行 [account_storage_permissions.sql](../supabase/manual/account_storage_permissions.sql)，並依各功能需求套用其 SQL。確認 SQL 的 `atlas_storage_owner_id()` 和正式的 `ADMIN_LINE_USER_ID` 一致。
2. 部署 `user-settings`、`chart-drawings`、`monitor-signals`、`market-chart`。既有 GitHub 部署流程會在合併至 `main` 後執行。四個函式採用 `--no-verify-jwt`，函式內分別驗證 Supabase Auth、LINE ID token 或裝置 token。
3. 繼續使用現有 LINE Channel 設定和 Python 報告推播憑證。要讓 Atlas Edge 監控提醒也傳送 LINE 時，在 Edge Functions Secrets 設定 `ATLAS_LINE_CHANNEL_ACCESS_TOKEN`，使用與 LINE 登入同一個 LINE Provider 的 Messaging API channel access token。有儲存授權但未連結 LINE 的 `E` 帳號保持 Web Push 通道。

### PR2 信箱登入介面

1. Supabase Dashboard 的 Authentication 啟用 Email provider 與新使用者註冊。把 Email OTP 長度設為 6，最短寄送間隔設為 60 秒，並設定適用於正式使用者的自訂 SMTP 和寄送配額。填寫正式 Atlas Site URL 並保留現有合法的 Redirect URLs。
2. 在 Email Templates 的 **Magic Link** 和 **Confirm signup** 模板放入 `{{ .Token }}` 並指示使用者將六位數驗證碼填回 Atlas。以正式 SMTP 分別測試新信箱註冊和既有信箱登入。介面會使用 `signInWithOtp` 寄送並用 `verifyOtp` 驗證。 [Supabase 信箱登入文件](https://supabase.com/docs/guides/auth/auth-email-passwordless#with-otp)
3. 在 GitHub Actions repository variable 設定同一 Supabase 專案的 `SUPABASE_PUBLISHABLE_KEY`。Atlas 建置從這個變數設定 `VITE_SUPABASE_PUBLISHABLE_KEY`。瀏覽器只使用公開金鑰，service-role key 保存在伺服器端。PR2 沿用 PR1 的 SQL。

### PR3 管理員搜尋

在 SQL Editor 執行 [atlas_admin_account_search.sql](../supabase/manual/atlas_admin_account_search.sql)，再部署 `user-settings` 並發布 Atlas。登入為管理員後依信箱及帳號 key 各查一次，再以一般帳號確認管理員入口與搜尋結果皆不可見。

兩個新 SQL 檔均可重複執行。需要回滾時先恢復上一版前端和 Edge Functions，保留已使用的帳號連結、既有資料及接受 `E` key 的約束。搜尋 RPC 可單獨移除，順序記在其 SQL 檔開頭。原有儲存與匯入規則見 [Atlas 儲存授權](ACCOUNT_STORAGE_PERMISSIONS.md)。
