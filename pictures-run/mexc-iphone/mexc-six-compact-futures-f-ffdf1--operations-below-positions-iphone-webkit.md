# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: mexc.spec.ts >> six compact futures fit the phone, total equity once, and keep connection operations below positions
- Location: e2e-site/mexc.spec.ts:846:1

# Error details

```
Error: expect(received).toBeLessThanOrEqual(expected)

Expected: <= 600
Received:    609.765625
```

# Page snapshot

```yaml
- generic [ref=e3]:
  - banner [ref=e4]:
    - heading "自選" [level=1] [ref=e5]
    - generic [ref=e6]:
      - button "新增清單" [ref=e7] [cursor=pointer]
      - button "搜尋股票" [ref=e9] [cursor=pointer]
      - button "顯示設定" [ref=e13] [cursor=pointer]
  - main [ref=e17]:
    - generic [ref=e20]:
      - region "自選行情" [ref=e22]:
        - generic [ref=e23]:
          - group "行情來源" [ref=e24]:
            - button "我的清單" [ref=e25] [cursor=pointer]
            - button "LINE 熱門" [ref=e26] [cursor=pointer]
            - button "突破訊號" [ref=e27] [cursor=pointer]
          - group "自選檢視" [ref=e28]:
            - button "持股" [pressed] [ref=e29] [cursor=pointer]
      - region "持股" [ref=e30]:
        - generic [ref=e31]:
          - generic [ref=e32]:
            - text: 持股帳戶
            - combobox "持股帳戶" [ref=e33]:
              - option "全部帳號"
              - option "MEXC · USDT" [selected]
          - generic [ref=e34]:
            - text: 排序
            - combobox "持股排序" [ref=e35]:
              - option "市值" [selected]
              - option "損益金額"
              - option "損益 %"
          - link "匯入與設定" [ref=e37]:
            - /url: "#holdings-account-actions"
        - region "帳戶損益" [ref=e38]:
          - heading "MEXC · USDT" [level=3] [ref=e39]
          - region "帳戶本金摘要" [ref=e40]:
            - generic [ref=e41]:
              - generic [ref=e42]:
                - term [ref=e43]: 本金報酬率
                - definition [ref=e44]:
                  - strong [ref=e45]: —
              - generic [ref=e46]:
                - term [ref=e47]: 賺賠
                - definition [ref=e48]:
                  - strong [ref=e49]: —
              - generic [ref=e50]:
                - term [ref=e51]: 帳戶總值
                - definition [ref=e52]: 15,900.12 USDT
              - generic [ref=e53]:
                - term [ref=e54]: 本金
                - definition [ref=e55]: —
            - group [ref=e56]:
              - generic "計算說明與更新時間" [ref=e57] [cursor=pointer]
          - region "合約部位" [ref=e58]:
            - generic [ref=e59]:
              - heading "合約部位" [level=4] [ref=e60]
              - generic [ref=e61]: 合約權益計入美股總計
            - paragraph [ref=e62]: 合約資料時間 2026/10/28 18:00
            - generic [ref=e63]:
              - article "HELD0_USDT 多單 合約部位" [ref=e64]:
                - generic [ref=e65]:
                  - heading "HELD0_USDT 多 10× · 逐倉" [level=5] [ref=e66]:
                    - button "HELD0_USDT" [ref=e67] [cursor=pointer]
                    - generic [ref=e68]: 多
                    - generic [ref=e69]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e70]:
                    - strong [ref=e71]: "-0.50 USDT"
                    - generic [ref=e72]: "-1.67%"
                - paragraph [ref=e73]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e74]:
                  - generic [ref=e75]:
                    - term [ref=e76]: 數量（HELD0）
                    - definition [ref=e77]: "0.0005"
                  - generic [ref=e78]:
                    - term [ref=e79]: 開倉均價
                    - definition [ref=e80]: 60,000.00
                  - generic [ref=e81]:
                    - term [ref=e82]: 標記價
                    - definition [ref=e83]: 59,000.00
                  - generic [ref=e84]:
                    - term [ref=e85]: 強平價
                    - definition [ref=e86]: 54,000.00
                - group:
                  - generic "更多" [ref=e87] [cursor=pointer]
              - article "HELD1_USDT 多單 合約部位" [ref=e88]:
                - generic [ref=e89]:
                  - heading "HELD1_USDT 多 10× · 逐倉" [level=5] [ref=e90]:
                    - button "HELD1_USDT" [ref=e91] [cursor=pointer]
                    - generic [ref=e92]: 多
                    - generic [ref=e93]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e94]:
                    - strong [ref=e95]: "-0.50 USDT"
                    - generic [ref=e96]: "-1.67%"
                - paragraph [ref=e97]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e98]:
                  - generic [ref=e99]:
                    - term [ref=e100]: 數量（HELD1）
                    - definition [ref=e101]: "0.0005"
                  - generic [ref=e102]:
                    - term [ref=e103]: 開倉均價
                    - definition [ref=e104]: 60,000.00
                  - generic [ref=e105]:
                    - term [ref=e106]: 標記價
                    - definition [ref=e107]: 59,000.00
                  - generic [ref=e108]:
                    - term [ref=e109]: 強平價
                    - definition [ref=e110]: 54,000.00
                - group:
                  - generic "更多" [ref=e111] [cursor=pointer]
              - article "HELD2_USDT 多單 合約部位" [ref=e112]:
                - generic [ref=e113]:
                  - heading "HELD2_USDT 多 10× · 逐倉" [level=5] [ref=e114]:
                    - button "HELD2_USDT" [ref=e115] [cursor=pointer]
                    - generic [ref=e116]: 多
                    - generic [ref=e117]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e118]:
                    - strong [ref=e119]: "-0.50 USDT"
                    - generic [ref=e120]: "-1.67%"
                - paragraph [ref=e121]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e122]:
                  - generic [ref=e123]:
                    - term [ref=e124]: 數量（HELD2）
                    - definition [ref=e125]: "0.0005"
                  - generic [ref=e126]:
                    - term [ref=e127]: 開倉均價
                    - definition [ref=e128]: 60,000.00
                  - generic [ref=e129]:
                    - term [ref=e130]: 標記價
                    - definition [ref=e131]: 59,000.00
                  - generic [ref=e132]:
                    - term [ref=e133]: 強平價
                    - definition [ref=e134]: 54,000.00
                - group:
                  - generic "更多" [ref=e135] [cursor=pointer]
              - article "HELD3_USDT 多單 合約部位" [ref=e136]:
                - generic [ref=e137]:
                  - heading "HELD3_USDT 多 10× · 逐倉" [level=5] [ref=e138]:
                    - button "HELD3_USDT" [ref=e139] [cursor=pointer]
                    - generic [ref=e140]: 多
                    - generic [ref=e141]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e142]:
                    - strong [ref=e143]: "-0.50 USDT"
                    - generic [ref=e144]: "-1.67%"
                - paragraph [ref=e145]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e146]:
                  - generic [ref=e147]:
                    - term [ref=e148]: 數量（HELD3）
                    - definition [ref=e149]: "0.0005"
                  - generic [ref=e150]:
                    - term [ref=e151]: 開倉均價
                    - definition [ref=e152]: 60,000.00
                  - generic [ref=e153]:
                    - term [ref=e154]: 標記價
                    - definition [ref=e155]: 59,000.00
                  - generic [ref=e156]:
                    - term [ref=e157]: 強平價
                    - definition [ref=e158]: 54,000.00
                - group:
                  - generic "更多" [ref=e159] [cursor=pointer]
              - article "HELD4_USDT 多單 合約部位" [ref=e160]:
                - generic [ref=e161]:
                  - heading "HELD4_USDT 多 10× · 逐倉" [level=5] [ref=e162]:
                    - button "HELD4_USDT" [ref=e163] [cursor=pointer]
                    - generic [ref=e164]: 多
                    - generic [ref=e165]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e166]:
                    - strong [ref=e167]: "-0.50 USDT"
                    - generic [ref=e168]: "-1.67%"
                - paragraph [ref=e169]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e170]:
                  - generic [ref=e171]:
                    - term [ref=e172]: 數量（HELD4）
                    - definition [ref=e173]: "0.0005"
                  - generic [ref=e174]:
                    - term [ref=e175]: 開倉均價
                    - definition [ref=e176]: 60,000.00
                  - generic [ref=e177]:
                    - term [ref=e178]: 標記價
                    - definition [ref=e179]: 59,000.00
                  - generic [ref=e180]:
                    - term [ref=e181]: 強平價
                    - definition [ref=e182]: 54,000.00
                - group:
                  - generic "更多" [ref=e183] [cursor=pointer]
              - article "HELD5_USDT 多單 合約部位" [ref=e184]:
                - generic [ref=e185]:
                  - heading "HELD5_USDT 多 10× · 逐倉" [level=5] [ref=e186]:
                    - button "HELD5_USDT" [ref=e187] [cursor=pointer]
                    - generic [ref=e188]: 多
                    - generic [ref=e189]: 10× · 逐倉
                  - generic "未實現盈虧／報酬率" [ref=e190]:
                    - strong [ref=e191]: "-0.50 USDT"
                    - generic [ref=e192]: "-1.67%"
                - paragraph [ref=e193]: 進場金額 30.00，其中保證金 30.00 USDT
                - generic [ref=e194]:
                  - generic [ref=e195]:
                    - term [ref=e196]: 數量（HELD5）
                    - definition [ref=e197]: "0.0005"
                  - generic [ref=e198]:
                    - term [ref=e199]: 開倉均價
                    - definition [ref=e200]: 60,000.00
                  - generic [ref=e201]:
                    - term [ref=e202]: 標記價
                    - definition [ref=e203]: 59,000.00
                  - generic [ref=e204]:
                    - term [ref=e205]: 強平價
                    - definition [ref=e206]: 54,000.00
                - group:
                  - generic "更多" [ref=e207] [cursor=pointer]
            - group [ref=e208]:
              - generic "合約帳戶摘要" [ref=e209] [cursor=pointer]
              - group [ref=e210]:
                - generic "完整精度" [ref=e211] [cursor=pointer]
          - generic [ref=e212]:
            - article "BTC/USDT 持股" [ref=e213]:
              - group [ref=e214]:
                - generic "BTC/USDT 持股明細" [ref=e215] [cursor=pointer]:
                  - generic [ref=e216]:
                    - button "BTC/USDT" [ref=e217]
                    - generic: 持股明細
                  - generic [ref=e218]:
                    - generic [ref=e219]: 數量
                    - generic [ref=e220]: "0.12"
                    - generic "50000" [ref=e221]: 均價 50,000.00
                  - generic [ref=e222]:
                    - generic [ref=e223]: 市值
                    - generic "7800" [ref=e224]: 7,800.00
                    - generic "6000" [ref=e225]: 進場 6,000.00
                  - generic [ref=e226]:
                    - generic [ref=e227]: 未實現盈虧
                    - generic "1800" [ref=e229]: +1,800.00
                    - generic "30" [ref=e231]: +30.00%
                - group [ref=e232]:
                  - generic "完整精度" [ref=e233] [cursor=pointer]
            - article "ETH/USDT 持股" [ref=e234]:
              - group [ref=e235]:
                - generic "ETH/USDT 持股明細" [ref=e236] [cursor=pointer]:
                  - generic [ref=e237]:
                    - button "ETH/USDT" [ref=e238]
                    - generic: 持股明細
                  - generic [ref=e239]:
                    - generic [ref=e240]: 數量
                    - generic [ref=e241]: "2"
                    - generic "3000" [ref=e242]: 均價 3,000.00
                  - generic [ref=e243]:
                    - generic [ref=e244]: 市值
                    - generic "7000" [ref=e245]: 7,000.00
                    - generic "6000" [ref=e246]: 進場 6,000.00
                  - generic [ref=e247]:
                    - generic [ref=e248]: 未實現盈虧
                    - generic "1000" [ref=e250]: +1,000.00
                    - generic "16.666666666666666667" [ref=e252]: +16.67%
                - group [ref=e253]:
                  - generic "完整精度" [ref=e254] [cursor=pointer]
            - article "USDT/USDT 持股" [ref=e255]:
              - group [ref=e256]:
                - generic "USDT/USDT 持股明細" [ref=e257] [cursor=pointer]:
                  - generic [ref=e258]:
                    - button "USDT/USDT" [disabled] [ref=e259]
                    - generic: 持股明細
                  - generic [ref=e260]:
                    - generic [ref=e261]: 數量
                    - generic [ref=e262]: "100"
                    - generic "1" [ref=e263]: 均價 1.00
                  - generic [ref=e264]:
                    - generic [ref=e265]: 市值
                    - generic "100" [ref=e266]: "100.00"
                    - generic "100" [ref=e267]: 進場 100.00
                  - generic [ref=e268]:
                    - generic [ref=e269]: 未實現盈虧
                    - generic [ref=e270]: "0.00"
                    - generic "0" [ref=e272]: 0.00%
                - group [ref=e273]:
                  - generic "完整精度" [ref=e274] [cursor=pointer]
        - region "持股總計" [ref=e275]:
          - heading "持股總計" [level=3] [ref=e276]
          - region "美股總計" [ref=e278]:
            - heading "美股 含加密資產" [level=4] [ref=e279]
            - generic [ref=e280]:
              - generic [ref=e281]:
                - term [ref=e282]: 總市值／權益
                - definition [ref=e283]: 0.00 USD
              - generic [ref=e284]:
                - term [ref=e285]: 總成本／權益本金
                - definition [ref=e286]: 0.00 USD
              - generic [ref=e287]:
                - term [ref=e288]: 未實現盈虧
                - definition [ref=e289]:
                  - text: 0.00 USD
                  - generic [ref=e290]: （—）
            - generic "MEXC 本金小計" [ref=e291]:
              - paragraph [ref=e292]: MEXC 本金合計 — · 帳戶總值 15,900.12 USDT · 本金報酬率 —
            - paragraph [ref=e293]: 合約已實現損益（已同步紀錄） — USDT
            - paragraph [ref=e294]: 美股含加密資產已實現損益 — USD
            - region "持股總計的未平倉合約" [ref=e295]:
              - heading "未平倉合約" [level=5] [ref=e296]
              - list [ref=e297]:
                - listitem [ref=e298]:
                  - button "持股總計：HELD0_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e299] [cursor=pointer]: HELD0_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
                - listitem [ref=e300]:
                  - button "持股總計：HELD1_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e301] [cursor=pointer]: HELD1_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
                - listitem [ref=e302]:
                  - button "持股總計：HELD2_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e303] [cursor=pointer]: HELD2_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
                - listitem [ref=e304]:
                  - button "持股總計：HELD3_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e305] [cursor=pointer]: HELD3_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
                - listitem [ref=e306]:
                  - button "持股總計：HELD4_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e307] [cursor=pointer]: HELD4_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
                - listitem [ref=e308]:
                  - button "持股總計：HELD5_USDT，開啟 MEXC 圖表（尚無可確認的上市股票對照）" [ref=e309] [cursor=pointer]: HELD5_USDT
                  - text: · 多 · 5 口 · 未實現 -0.50 USDT
            - generic "USDT 分列總計" [ref=e310]:
              - paragraph [ref=e311]: 目前無 USDT/TWD 匯率或 USD/TWD 匯率，USDT 部位另列，未假設 USDT 與 USD 等值。
              - generic [ref=e312]:
                - generic [ref=e313]:
                  - term [ref=e314]: 總市值／權益
                  - definition [ref=e315]: 15,900.12 USDT
                - generic [ref=e316]:
                  - term [ref=e317]: 總成本／權益本金
                  - definition [ref=e318]: 13,112.46 USDT
                - generic [ref=e319]:
                  - term [ref=e320]: 未實現盈虧
                  - definition [ref=e321]:
                    - text: 2,787.66 USDT
                    - generic "21.259626340137548561" [ref=e322]: （21.26%）
          - paragraph [ref=e323]: 1 USD＝32.3659 TWD · 匯率日期 2026-10-22
          - group [ref=e324]:
            - generic "加總與換算說明" [ref=e325] [cursor=pointer]
          - paragraph [ref=e326]: 合約帳戶 1 資料時間 2026/10/28 18:00
          - group [ref=e327]:
            - generic "市場小計" [ref=e328] [cursor=pointer]
          - group [ref=e329]:
            - generic "台股賣出成本試算" [ref=e330] [cursor=pointer]
        - region "私人持倉回顧" [ref=e331]:
          - region "庫存歷史保存設定" [ref=e332]:
            - heading "庫存歷史保存設定" [level=3] [ref=e333]
            - paragraph [ref=e334]: 連結對帳單或 MEXC 後預設保存庫存。可隨時關閉；不會回推連結或開啟之前的庫存。
            - alert [ref=e335]:
              - text: 無法讀取庫存保存設定。
              - button "重試設定" [ref=e336] [cursor=pointer]
          - group [ref=e337]:
            - generic "持倉歷史與每週回顧" [ref=e338] [cursor=pointer]
        - generic [ref=e339]:
          - button "新增帳戶" [ref=e340] [cursor=pointer]
          - button "重新載入持股" [ref=e341] [cursor=pointer]
        - generic [ref=e342]:
          - button "匯入持股" [ref=e343] [cursor=pointer]
          - button "修正持股" [ref=e344] [cursor=pointer]
          - button "刪除帳戶" [ref=e345] [cursor=pointer]
          - link "本金與帳戶設定" [ref=e346]:
            - /url: "#holdings-account-settings"
        - region "MEXC 自動同步" [ref=e347]:
          - heading "MEXC 自動同步" [level=3] [ref=e348]
          - generic [ref=e349]:
            - generic [ref=e350]: 已連線 · 末四碼 9876 · 上次同步成功 2026/10/28 18:00
            - button "同步餘額（28 秒）" [disabled] [ref=e351]
          - group [ref=e352]:
            - generic "MEXC 連線設定" [ref=e353] [cursor=pointer]
            - group [ref=e354]:
              - generic "同步範圍與成本說明" [ref=e355] [cursor=pointer]
        - region "帳戶設定" [ref=e356]:
          - form "本金設定" [ref=e357]:
            - generic [ref=e358]:
              - text: 本金（USDT，選填）：現金加持股成本，不含目前賺賠
              - textbox "本金（USDT）" [ref=e359]
            - generic [ref=e360]:
              - button "儲存本金" [disabled] [ref=e361]
              - button "清除本金" [disabled] [ref=e362]
          - group [ref=e363]:
            - generic "帳戶小計" [ref=e364] [cursor=pointer]
          - group [ref=e365]:
            - generic "隱藏設定（已啟用）" [ref=e366] [cursor=pointer]
            - option "< 1 USDT" [selected]
            - option "< 10 USDT"
            - option "< 100 USDT"
            - option "自訂"
        - generic [ref=e368]:
          - text: 預設開啟
          - combobox "預設開啟帳戶" [ref=e369]:
            - option "全部帳號"
            - option "MEXC · USDT" [selected]
        - note [ref=e370]: 持股存在你的雲端帳號。
  - navigation "主要頁面" [ref=e371]:
    - button "自選" [ref=e372] [cursor=pointer]
    - button "市場" [ref=e376] [cursor=pointer]
    - button "選股" [ref=e383] [cursor=pointer]
    - button "個股" [ref=e386] [cursor=pointer]
    - button "我的" [ref=e392] [cursor=pointer]
```

# Test source

```ts
  778 |       broker: 'kgi',
  779 |       kind: 'tw-broker',
  780 |       currency: 'TWD',
  781 |     },
  782 |     holdings: [],
  783 |     revision: 1,
  784 |   });
  785 |   await page.reload();
  786 |   await page
  787 |     .getByRole('group', { name: '自選檢視' })
  788 |     .getByRole('button', { name: '持股', exact: true })
  789 |     .click();
  790 |   // 全部帳號 is the default now; pick the MEXC account explicitly (the account this test follows).
  791 |   await panel(page).getByRole('combobox', { name: '持股帳戶' }).selectOption(mexcId);
  792 |   await expect(mexc(page)).toContainText('已連線');
  793 |   const spotReads = () => f.upstream.filter((c) => new URL(c.url).pathname === '/api/v3/account').length;
  794 |   const count = spotReads();
  795 |   await tick(page, f, 301000);
  796 |   await expect.poll(spotReads).toBe(count + 1);
  797 |   await expect(panel(page).getByRole('combobox', { name: '持股帳戶' })).toHaveValue(mexcId);
  798 |   await expect(mexc(page)).toBeVisible();
  799 |   expect(f.bodies.filter((body) => body.apiSecret)).toHaveLength(1);
  800 |   page.once('dialog', (dialog) => dialog.accept());
  801 |   await panel(page).getByRole('button', { name: '刪除帳戶', exact: true }).click();
  802 |   // The deleted account was being viewed, so the view falls back to 全部帳號 (the other account still listed).
  803 |   await expect(panel(page).getByRole('combobox', { name: '持股帳戶' })).toHaveValue('all');
  804 |   await expect(panel(page).getByRole('region', { name: '持股總計' })).not.toContainText('總計尚未完整');
  805 |   expect(f.connections.size).toBe(0);
  806 | });
  807 | 
  808 | test('BB PnL stays visible throughout refresh and a successful batch missing its quote, then recovers', async ({
  809 |   page,
  810 | }) => {
  811 |   const f = await setup(page);
  812 |   f.setBalances([{ asset: 'BB', free: '5', locked: '0' }]);
  813 |   f.setTickers([{ symbol: 'BBUSDT', price: '3' }]);
  814 |   await enterKeys(page);
  815 |   await mexc(page).getByRole('textbox', { name: 'BB 平均成本', exact: true }).fill('2');
  816 |   await mexc(page).getByRole('checkbox', { name: '已補上新增餘額的成本，並核對所有平均成本' }).check();
  817 |   await mexc(page).getByRole('button', { name: '確認成本並套用同步餘額' }).click();
  818 |   const row = panel(page).getByRole('article', { name: 'BB/USDT 持股', exact: true });
  819 |   const pnl = row.locator('.holding-number').last();
  820 |   await expect(pnl).toContainText('+5.00');
  821 |   await expect(pnl).toContainText('+50.00%');
  822 |   let resume!: () => void;
  823 |   const gate = new Promise<void>((resolve) => {
  824 |     resume = resolve;
  825 |   });
  826 |   f.onUpstream(async (path) => {
  827 |     if (path === '/api/v3/ticker/price') await gate;
  828 |   });
  829 |   f.setTickers([]);
  830 |   await tick(page, f, 301000);
  831 |   await expect.poll(() => f.bodies.filter((b) => b.action === 'holdings.mexc.sync').length).toBe(1);
  832 |   await expect(pnl).toContainText('+5.00');
  833 |   resume();
  834 |   f.onUpstream();
  835 |   await expect(row).toContainText('沿用上次報價');
  836 |   await expect(row).toContainText('2026/10/28 18:00');
  837 |   await expect(pnl).toContainText('+5.00');
  838 |   expect(f.errorLogs).toEqual([]);
  839 |   f.setTickers([{ symbol: 'BBUSDT', price: '4' }]);
  840 |   await tick(page, f, 301000);
  841 |   await expect(pnl).toContainText('+10.00');
  842 |   await expect(pnl).toContainText('+100.00%');
  843 |   await expect(row.getByRole('status')).toHaveCount(0);
  844 | });
  845 | 
  846 | test('six compact futures fit the phone, total equity once, and keep connection operations below positions', async ({
  847 |   page,
  848 | }, info) => {
  849 |   const f = await setup(page);
  850 |   f.setFutures(manyFuturesResponses(6));
  851 |   await enterKeys(page);
  852 |   await confirmCosts(page);
  853 |   const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
  854 |   await expect(region.getByRole('article')).toHaveCount(6);
  855 |   const settings = mexc(page).locator('.mexc-settings');
  856 |   await expect(settings).not.toHaveAttribute('open');
  857 |   const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  858 |   await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('15,900.12 USDT');
  859 |   await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('13,112.46 USDT');
  860 |   await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('2,787.66 USDT');
  861 |   await expect(totals).not.toContainText('不含合約（暫時無法讀取）');
  862 |   await panel(page).evaluate(el => { for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0; window.scrollTo(0, 0); });
  863 |   await page.clock.runFor(100);
  864 |   await settleLayout(page);
  865 |   // What went in: the size at the entry price, beside the margin actually paid, without opening 更多.
  866 |   await expect(region.locator('.mexc-position-entry').first()).toHaveText('進場金額 30.00，其中保證金 30.00 USDT');
  867 |   await expect(panel(page).getByRole('article', { name: 'BTC/USDT 持股' }).locator('summary.holding-compact-row')).toContainText('進場 6,000.00');
  868 |   const boxes = await region.getByRole('article').evaluateAll((nodes) =>
  869 |     nodes.map((node) => {
  870 |       const r = node.getBoundingClientRect();
  871 |       return { top: r.top, bottom: r.bottom, height: r.height };
  872 |     }),
  873 |   );
  874 |   expect(boxes.every((b) => b.height <= 100)).toBe(true);
  875 |   expect(boxes[0]!.top).toBeGreaterThanOrEqual(0);
  876 |   if (info.project.name.includes('mobile') || info.project.name.includes('iphone')) {
  877 |     // The return comes first, as the owner asked; the first contracts still follow on the same screen.
> 878 |     expect(boxes[1]!.bottom).toBeLessThanOrEqual(await page.evaluate(() => innerHeight - 64));
      |                              ^ Error: expect(received).toBeLessThanOrEqual(expected)
  879 |   }
  880 |   expect((await mexc(page).boundingBox())!.y).toBeGreaterThan((await region.boundingBox())!.y);
  881 |   const principal = panel(page).getByRole('region', { name: '帳戶本金摘要', exact: true });
  882 |   await expect(principal).toBeVisible();
  883 |   const positions = (await region.boundingBox())!;
  884 |   const top = (await principal.boundingBox())!;
  885 |   expect(positions.y).toBeGreaterThanOrEqual(top.y + top.height);
  886 |   await expect(principal.locator('dt').first()).toHaveText('本金報酬率');
  887 |   expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  888 |   await page.screenshot({ path: info.outputPath('holdings-compact-futures.png') });
  889 |   await totals.scrollIntoViewIfNeeded();
  890 |   await page.screenshot({ path: info.outputPath('holdings-separated-totals.png') });
  891 |   const before = (await region.getByRole('article').first().textContent())!;
  892 |   let resume!: () => void;
  893 |   const gate = new Promise<void>((resolve) => {
  894 |     resume = resolve;
  895 |   });
  896 |   f.onUpstream(async (path) => {
  897 |     if (path === positionsPath) await gate;
  898 |   });
  899 |   await tick(page, f, 61000);
  900 |   await expect(region).toContainText('合約部位讀取中…');
  901 |   await expect(region.getByRole('article').first()).toHaveText(before);
  902 |   resume();
  903 |   f.onUpstream();
  904 |   await expect(region.getByText('合約部位讀取中…', { exact: true })).toHaveCount(0);
  905 |   f.setFutures({ ...manyFuturesResponses(6), [assetsPath]: null });
  906 |   await tick(page, f, 61000);
  907 |   await expect(totals).toContainText('不含合約（暫時無法讀取）');
  908 |   await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('14,900.00 USDT');
  909 |   await expect(region.getByRole('article').first()).toHaveText(before);
  910 |   await privateStorage(page);
  911 | });
  912 | 
  913 | 
  914 | test('display rounds money and low prices while More and hover preserve raw futures precision', async ({ page }) => {
  915 |   const f = await setup(page); const source = futuresResponses();
  916 |   const positions = source[positionsPath] as Record<string, unknown>[];
  917 |   positions[0]!.unRealizedPnl = '-0.534999123456';
  918 |   positions[0]!.holdAvgPrice = '0.0432123456';
  919 |   (source[tickerPath] as Record<string, unknown>[])[0]!.fairPrice = '0.000123456789';
  920 |   f.setFutures(source); await enterKeys(page); await confirmCosts(page);
  921 |   const row = panel(page).getByRole('article', { name: 'BTC_USDT 多單 合約部位' });
  922 |   await expect(row.locator('.mexc-position-head strong')).toHaveText('-0.53 USDT');
  923 |   await expect(row.locator('.mexc-position-head strong')).toHaveAttribute('title', '-0.534999123456');
  924 |   await expect(row.locator('.mexc-position-grid')).toContainText('0.04321');
  925 |   await expect(row.locator('.mexc-position-grid')).toContainText('0.0001235');
  926 |   await row.getByText('更多', { exact: true }).click();
  927 |   await expect(row.getByText(/原始精度/)).toContainText('-0.534999123456');
  928 |   await expect(row.locator('.mexc-position-more')).toContainText('0.0432123456 USDT');
  929 |   expect(JSON.stringify(f.documents.get(MEXC_USER))).not.toContain('0.0432123456');
  930 | });
  931 | 
  932 | test('[mexc-chart] opens BlackBerry, PayPal and the Russell 2000 without confusing BounceBit for a stock', async ({ page }) => {
  933 |   const f = await setup(page);
  934 |   f.setBalances([
  935 |     { asset: 'BTC', free: '0.1', locked: '0' },
  936 |     { asset: 'ETH', free: '2', locked: '0' },
  937 |     { asset: 'USDT', free: '100', locked: '0' },
  938 |     { asset: 'IWMON', free: '1', locked: '0' },
  939 |   ]);
  940 |   f.setTickers([
  941 |     { symbol: 'BTCUSDT', price: '65000' },
  942 |     { symbol: 'ETHUSDT', price: '3500' },
  943 |     { symbol: 'IWMONUSDT', price: '280' },
  944 |   ]);
  945 |   const futures = futuresResponses();
  946 |   const position = (futures[positionsPath] as Record<string, unknown>[])[0]!;
  947 |   const contracts = [
  948 |     { symbol: 'BBSTOCK_USDT', fairPrice: '9' },
  949 |     { symbol: 'BB_USDT', fairPrice: '0.05' },
  950 |     { symbol: 'PYPLSTOCK_USDT', fairPrice: '60' },
  951 |     { symbol: 'ANTHROPIC_USDT', fairPrice: '130' },
  952 |     { symbol: 'IWM_USDT', fairPrice: '280' },
  953 |     { symbol: 'SPY_USDT', fairPrice: '700' },
  954 |   ];
  955 |   f.setFutures({
  956 |     ...futures,
  957 |     [positionsPath]: contracts.map(({ symbol }) => ({ ...position, symbol })),
  958 |     [detailPath]: contracts.map(({ symbol }) => ({ symbol, contractSize: '1' })),
  959 |     [tickerPath]: contracts,
  960 |   });
  961 |   await enterKeys(page);
  962 |   await confirmCosts(page, { IWMON: '260' });
  963 |   for (const [holding, symbol, label] of [
  964 |     ['BBSTOCK_USDT', 'BB', '個股'],
  965 |     ['PYPLSTOCK_USDT', 'PYPL', '個股'],
  966 |     ['ANTHROPIC_USDT', 'ANT', '個股'],
  967 |     ['IWM_USDT', '^RUT', '指數'],
  968 |     ['IWMON/USDT', '^RUT', '指數'],
  969 |     ['SPY_USDT', '^GSPC', '指數'],
  970 |   ]) {
  971 |     const entry = panel(page).getByRole('button', { name: holding, exact: true });
  972 |     await expect(entry).toHaveAttribute('title', `開啟 ${symbol} ${label}圖表`);
  973 |     await entry.click();
  974 |     await expect.poll(() => {
  975 |       const params = new URL(page.url()).searchParams;
  976 |       return [params.get('page'), params.get('symbol')];
  977 |     }).toEqual(['chart', symbol]);
  978 |     await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
```