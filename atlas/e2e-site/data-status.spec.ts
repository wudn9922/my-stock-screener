import { readFileSync } from "node:fs";
import { settleLayout } from "./layout";
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { isCompactConsole, openConsoleSection } from "./console-nav";
import { mockSite } from "./mocks";

const sources = ["ok", "late", "stale", "missing"].map((status, i) => ({
  id: String(i),
  name: ["全市場台股", "全市場美股", "利率（FRED）", "成長財務彙整"][i],
  market: ["TW", "US", "全球", "無"][i],
  status,
  dataDate: status === "missing" ? null : "2026-10-27",
  generatedAt:
    status === "missing"
      ? null
      : i === 1
        ? "2026-10-27"
        : "2026-10-28T01:23:00Z",
  expectedDate: "2026-10-28",
  lagTradingDays: i === 3 ? null : i,
  reason: `來源判定原因 ${i}`,
}));
const payload = {
  version: 1,
  generatedAt: "2026-10-28T10:00:00Z",
  summary: { ok: 4, late: 0, stale: 0, missing: 0 },
  sources,
  workflows: [
    {
      file: "schedule.yml",
      name: "每日報告",
      status: "completed",
      conclusion: "failure",
      startedAt: "2026-10-28T00:00:00Z",
      updatedAt: "2026-10-28T01:00:00Z",
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/123",
      delivery: {
        status: "missing", lastDispatchAt: "2026-10-25T09:00:00Z",
        lastReceiptSlot: "2026-10-25T08:47:00Z", missingSlots: ["2026-10-27T08:47:00Z"],
      },
      cadence: {
        cron: ["47 8 * * 0-5"], expectedIntervalMinutes: 1440,
        lastSuccessAt: "2026-10-25T09:15:00Z", status: "missing",
      },
    },
    {
      file: "universe-full.yml",
      name: "全市場資料",
      status: "completed",
      conclusion: "success",
      startedAt: "2026-10-28T00:00:00Z",
      updatedAt: "2026-10-28T01:00:00Z",
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/124",
      delivery: { status: "unknown", lastDispatchAt: null, lastReceiptSlot: null, missingSlots: [] },
      cadence: {
        cron: ["17 3 * * 1-6"], expectedIntervalMinutes: 1440,
        lastSuccessAt: null, status: "unknown",
      },
    },
    {
      file: "conservative-pe-ai.yml",
      name: "保守本益比 AI",
      status: "completed",
      conclusion: "success",
      startedAt: "2026-10-28T00:00:00Z",
      updatedAt: "2026-10-28T01:00:00Z",
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/125",
      delivery: { status: "not_expected", lastDispatchAt: null, lastReceiptSlot: null, missingSlots: [] },
    },
    {
      file: "market-calendar.yml",
      name: "市場行事曆",
      status: "completed",
      conclusion: "success",
      startedAt: "2026-10-28T00:00:00Z",
      updatedAt: "2026-10-28T01:00:00Z",
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/126",
      delivery: {
        status: "not_expected", lastDispatchAt: null,
        lastReceiptSlot: "2026-10-28T00:00:00Z", missingSlots: [],
      },
    },
  ],
};

test("US archive audit distinguishes recent signals from listed stocks before collection", async ({ page }) => {
  await mockSite(page);
  const archiveStaleUS = { observedAt: "2026-12-17T03:00:00Z", count: 436, signalOnly: 4,
    unknownIndex: 3, scanSessions: 19,
    reasonCounts: { "us-source-revision": 413, "incomplete-history": 7, "insufficient-budget": 7, unknown: 6,
      "nonpositive-or-nonfinite-price": 2, "nonpositive-or-nonfinite-price; alpaca:no-bar": 1 },
    sourceRevision: { reasonCounts: { "legacy-ohl": 259, "close-mismatch": 88, "invalid-row": 63, "history-gap": 3 },
      cooldown: 335, due: 78, legacyEligible: 199 } };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload,
    generatedAt: "2026-12-17T04:00:00Z", archiveStaleUS } }));
  await page.goto("./?page=console&view=status");
  const audit = page.getByRole("region", { name: "美股封存落後原因" });
  await expect(audit).toContainText("收集前共 436 檔");
  await expect(audit).toContainText("現行名單 432 檔，另有近期訊號 4 檔");
  await expect(audit).toContainText("美股來源修正比對未通過 413 檔");
  await expect(audit).toContainText("尚無足夠紀錄判斷 6 檔");
  await expect(audit).toContainText("近期訊號紀錄 19/21 日，另有 3 檔");
  await audit.getByText("來源修正暫緩細分", { exact: true }).click();
  await expect(audit.getByText("舊規則：開高低差異 259 檔")).toBeVisible();
  await expect(audit.getByText("收盤價比對未通過 88 檔")).toBeVisible();
  await expect(audit.getByText("來源或封存資料列無效 63 檔")).toBeVisible();
  await expect(audit.getByText("歷史交易日不完整 3 檔")).toBeVisible();
  await expect(audit).toContainText("等待重試 335 檔 · 已可重試 78 檔");
  await expect(audit).toContainText("199 檔曾被舊開高低規則擋住，可優先重新核對，不代表資料已回補");
  await audit.scrollIntoViewIfNeeded();
  await settleLayout(page);
  expect(await audit.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});

test("news capture failures show the retained snapshot age, not a trading-day lag", async ({ page }) => {
  await mockSite(page);
  const shot = { ...sources[2], id: "news-shot-barrons", name: "Barron's 新聞截圖", market: "US",
    expectedDate: null, lagTradingDays: null, reason: "連續 3 次截圖失敗（連線重設），沿用舊圖。存檔距今 82 小時。" };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, sources: [shot] } }));
  await page.goto("./?page=console&view=status");
  const row = page.locator(".data-status-source").filter({ hasText: shot.name });
  await row.locator("summary").click();
  await expect(row).toContainText(shot.reason);
  await expect(row).not.toContainText("交易日");
});

test("我的 status selection survives reload and browser Back/Forward", async ({ page }) => {
  await mockSite(page);
  await page.route("**/report/data-status.json", route => route.fulfill({ json: payload }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  await expect(page).toHaveURL(/page=console&view=status$/);
  await expect(panel).toBeVisible();
  await page.reload();
  await expect(panel).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/page=console$/);
  await expect(panel).toBeHidden();
  if (isCompactConsole(page)) await expect(page.getByRole("link", { name: /^資料狀態/ })).toBeVisible();
  else await expect(page.getByRole("button", { name: "均線參數", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.goForward();
  await expect(page).toHaveURL(/page=console&view=status$/);
  await expect(panel).toBeVisible();
});

test("status tab groups all states, Taiwan time, explanations and Actions links without loading large inputs", async ({
  page,
}, info) => {
  await mockSite(page);
  const requested: string[] = [];
  page.on("request", (request) => requested.push(request.url()));
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/report/data-status.json", (route) =>
    route.fulfill({ json: payload }),
  );
  await page.goto("./?page=console");
  if (!isCompactConsole(page)) await expect(page.getByRole("group", { name: "控制台分頁" })).toBeVisible();
  await openConsoleSection(page, "status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  await expect(panel.getByRole("status")).toContainText(
    "1 項延遲・1 項過期・1 項缺少",
  );
  for (const label of ["台股", "美股", "全球", "其他"])
    await expect(
      panel.getByRole("region", { name: `${label}資料狀態` }),
    ).toBeVisible();
  await expect(
    panel.locator(".data-status-badge").filter({ hasText: /^正常$/ }),
  ).toHaveCount(1);
  await expect(
    panel.locator(".data-status-badge").filter({ hasText: /^延遲$/ }),
  ).toHaveCount(1);
  await expect(
    panel.locator(".data-status-badge").filter({ hasText: /^過期$/ }),
  ).toHaveCount(1);
  await expect(
    panel.locator(".data-status-badge").filter({ hasText: /^缺少$/ }),
  ).toHaveCount(1);
  await expect(panel).toContainText("2026/10/28 09:23");
  await expect(panel).toContainText("更新 2026-10-27");
  await expect(panel).not.toContainText("（僅日期）");
  await expect(panel).not.toContainText("更新 未提供");
  await expect(panel.getByRole("heading", { level: 2 })).toHaveCount(0);
  await expect(panel.getByText("來源判定原因 0", { exact: true })).toBeHidden();
  await panel.locator("summary").filter({ hasText: "全市場台股" }).click();
  await expect(
    panel.getByText("來源判定原因 0", { exact: true }),
  ).toBeVisible();
  await expect(panel.getByRole("link", { name: "每日報告 ↗" })).toHaveAttribute(
    "href",
    /actions\/runs\/123$/,
  );
  await expect(panel).toContainText("失敗");
  await expect(panel).toContainText("成功");
  const workflow = panel.getByRole("listitem").filter({ has: page.getByRole("link", { name: "每日報告 ↗" }) });
  await expect(workflow).toContainText("缺少成功執行");
  await expect(workflow).toContainText("預期間隔 1 天");
  await expect(workflow).toContainText("最近成功 2026/10/25 17:15");
  const missing = workflow.getByText("外部觸發未抵達", { exact: true });
  await expect(missing).toHaveClass(/\bis-missing\b/);
  const warningColor = await workflow.getByText("失敗", { exact: true }).evaluate(badge => getComputedStyle(badge).color);
  await expect(missing).toHaveCSS("color", warningColor);
  await expect(workflow).toContainText("最近外部觸發 2026/10/25 17:00");
  await expect(workflow).toContainText("最近收據時段 2026/10/25 16:47");
  await expect(workflow).toContainText("未抵達時段 2026/10/27 16:47");
  const unavailable = panel.getByRole("listitem").filter({ has: page.getByRole("link", { name: "全市場資料 ↗" }) });
  const unknown = unavailable.getByText("無法判定", { exact: true });
  await expect(unknown).toHaveClass(/\bis-unknown\b/);
  await expect(unknown).toHaveCSS("border-top-style", "dashed");
  await expect(unknown).not.toHaveCSS("color", warningColor);
  const unknownCadence = unavailable.getByText("無法確認排程", { exact: true });
  await expect(unknownCadence).toHaveClass(/\bis-unknown\b/);
  await expect(unknownCadence).toHaveCSS("border-top-style", "dashed");
  await expect(unknownCadence).not.toHaveCSS("color", warningColor);
  await expect(unavailable).not.toContainText("外部觸發未抵達");
  const githubOnly = panel.getByRole("listitem").filter({ has: page.getByRole("link", { name: "保守本益比 AI ↗" }) });
  const notExpected = githubOnly.getByText("未設定外部觸發", { exact: true });
  await expect(notExpected).toBeVisible();
  await expect(notExpected).not.toHaveCSS("color", warningColor);
  await expect(githubOnly).not.toContainText(/外部觸發未抵達|未抵達時段|最近外部觸發/);
  const scheduleOnly = panel.getByRole("listitem").filter({ has: page.getByRole("link", { name: "市場行事曆 ↗" }) });
  await expect(scheduleOnly).toContainText("未設定外部觸發");
  await expect(scheduleOnly).toContainText("最近收據時段 2026/10/28 08:00");
  await expect(scheduleOnly).not.toContainText(/外部觸發未抵達|最近外部觸發/);
  expect(
    requested.some((url) =>
      /\/report\/(universe|breadth|growth)\.json/.test(url),
    ),
  ).toBe(false);
  await page.setViewportSize({ width: 390, height: 844 });
  // At 390px 我的 is the grouped list; its 資料狀態 sub-view holds the same panel.
  await openConsoleSection(page, "status");
  await expect(panel).toBeVisible();
  expect(
    await page.evaluate(
      () => document.scrollingElement!.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
  await settleLayout(page);
  for (const button of await page
    .getByRole("button", { name: /^(返回我的|重新載入狀態)$/ })
    .all())
    expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  await page.screenshot({
    path: info.outputPath("data-status-390.png"),
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("all healthy sources display 全部正常", async ({ page }) => {
  await mockSite(page);
  await page.route("**/report/data-status.json", (route) =>
    route.fulfill({
      json: {
        ...payload,
        sources: sources.map((source) => ({ ...source, status: "ok" })),
      },
    }),
  );
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  await expect(
    page.locator('.data-status-summary').getByRole('status').filter({ hasText: /^全部正常$/ }),
  ).toBeVisible();
});

test("[B18 DS1] stale publication is explicit and a fresh replacement clears the warning", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-16T07:20:00Z"));
  await mockSite(page);
  let snapshot = "2026-12-15T15:42:31Z";
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, generatedAt: snapshot } }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const summary = page.locator(".data-status-summary");
  await expect(summary.getByRole("alert")).toContainText("狀態快照過期");
  await expect(summary).toContainText("23:42");
  await expect(summary.getByRole("alert")).toContainText("不能代表工作目前仍在執行");
  snapshot = "2026-12-16T07:19:00Z";
  await summary.getByRole("button", { name: "重新載入狀態" }).click();
  await expect(summary).toContainText("15:19");
  await expect(summary.getByRole("alert")).toHaveCount(0);
});

test("missing, malformed and offline status files keep settings usable and support retry", async ({
  page,
}) => {
  await mockSite(page);
  let mode = "missing";
  await page.route("**/report/data-status.json", (route) =>
    mode === "offline"
      ? route.abort()
      : mode === "missing"
        ? route.fulfill({ status: 404 })
        : mode === "invalid"
          ? route.fulfill({ contentType: "text/html", body: "<html>" })
          : route.fulfill({ json: payload }),
  );
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  await expect(page.getByRole("alert")).toContainText("資料狀態檔尚未產生");
  for (const next of ["invalid", "offline"]) {
    mode = next;
    await page.getByRole("button", { name: "重新載入", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText(
      "無法連線或讀取資料狀態檔",
    );
  }
  mode = "ok";
  await page.getByRole("button", { name: "重新載入", exact: true }).click();
  await expect(
    page.getByRole("region", { name: "資料狀態", exact: true }),
  ).toBeVisible();
  await openConsoleSection(page, "display");
  // Phones and tablets open the install and version controls as their own sub-view.
  await expect(
    isCompactConsole(page)
      ? page.getByRole("region", { name: "安裝 Atlas", exact: true })
      : page.getByRole("region", { name: "顯示與App", exact: true }),
  ).toBeVisible();
});


test("chip status rows show independent dates, retained data and weekly age; old snapshots do not imply fresh sources", async ({ page }) => {
  await mockSite(page);
  const requested: string[] = [];
  page.on("request", request => requested.push(request.url()));
  const chips = [
    { id: "chips-twse", name: "台股籌碼 TWSE（上市外資）", market: "TW", status: "ok",
      dataDate: "2026-10-28", generatedAt: null, expectedDate: "2026-10-28", lagTradingDays: 0, reason: "已達正常更新範圍" },
    { id: "chips-tpex", name: "台股籌碼 TPEx（上櫃外資）", market: "TW", status: "stale",
      dataDate: "2026-10-27", generatedAt: null, expectedDate: "2026-10-28", lagTradingDays: 1, reason: "來源本次更新失敗，沿用舊資料" },
    { id: "chips-tdcc", name: "台股籌碼 TDCC（集保股東）", market: "TW", status: "ok",
      dataDate: "2026-10-23", generatedAt: null, expectedDate: "2026-10-23", lagTradingDays: null, ageCalendarDays: 5, reason: "每週更新" },
  ];
  let legacy = false;
  await page.route("**/report/data-status.json", route => route.fulfill({
    json: {
      ...payload,
      sources: legacy ? chips.map(row => ({
        ...row, status: "missing", dataDate: null, generatedAt: null, lagTradingDays: null,
        ...(row.id === "chips-tdcc" ? { ageCalendarDays: null } : {}),
        reason: "無法判定：舊版籌碼快照未提供各來源日期及狀態；不能以整包 generatedAt 推定已更新。",
      })) : chips,
    },
  }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  const tw = panel.getByRole("region", { name: "台股資料狀態" });
  const item = (name: string) => tw.locator(".data-status-source").filter({ has: page.getByText(name, { exact: true }) });
  for (const [name, day, status] of [
    ["台股籌碼 TWSE（上市外資）", "2026-10-28", "正常"],
    ["台股籌碼 TPEx（上櫃外資）", "2026-10-27", "過期"],
    ["台股籌碼 TDCC（集保股東）", "2026-10-23", "正常"],
  ]) {
    const row = item(name!);
    await expect(row.locator(".data-status-badge")).toHaveText(status!);
    await expect(row.locator(".data-status-dates")).toContainText("資料日 " + day);
    await expect(row.locator(".data-status-dates")).not.toContainText("更新");
  }
  await expect(panel.getByRole("status")).toContainText("0 項延遲・1 項過期・0 項缺少");
  const twse = item(chips[0]!.name);
  await twse.locator("summary").click();
  await expect(twse).toContainText("個股圖表的授權 FinMind 來源另計");
  const tpex = item(chips[1]!.name);
  await tpex.locator("summary").click();
  await expect(tpex).toContainText("沿用舊資料");
  const tdcc = item(chips[2]!.name);
  await tdcc.locator("summary").click();
  await expect(tdcc.getByText("每週更新 · 最近應更新週 2026-10-23", { exact: true })).toBeVisible();
  await expect(tdcc.getByText("距資料日 5 個日曆日（僅供參考）", { exact: true })).toBeVisible();
  await expect(tdcc.getByText(/落後.*個交易日/)).toHaveCount(0);

  legacy = true;
  await panel.getByRole("button", { name: "重新載入狀態" }).click();
  await expect(panel.getByRole("status")).toContainText("0 項延遲・0 項過期・3 項缺少");
  await expect(tw.locator(".data-status-badge").filter({ hasText: /^缺少$/ })).toHaveCount(3);
  for (const chip of chips) {
    const row = item(chip.name);
    await expect(row.locator(".data-status-dates")).toContainText("資料日 未提供");
    await row.locator("summary").click();
    await expect(row.getByText(/舊版籌碼快照未提供各來源日期及狀態/)).toBeVisible();
  }
  expect(requested.some(url => /\/report\/tw-chips[./]/.test(url))).toBe(false);
});


test("quality holds show safe reasons and change versus the last valid snapshot, never missing as zero", async ({ page }) => {
  await mockSite(page);
  const requested: string[] = [];
  page.on("request", request => requested.push(request.url()));
  const observedAt = "2026-10-28T10:00:00Z";
  let showHolds = true;
  await page.route("**/report/data-status.json", route => route.fulfill({
    json: {
      ...payload,
      sources: sources.map(source => ({ ...source, status: "ok" })),
      ...(showHolds ? { heldInputs: {
        archiveTW: {
          observedAt, count: 2, reasonCounts: { "incomplete-history": 2 },
          samples: [
            { symbol: "2330.TW", reason: "incomplete-history", failReason: "private detail" },
            { symbol: "2317.TW", reason: "incomplete-history" },
          ],
          change: { previousObservedAt: "2026-10-27T10:00:00Z", previousCount: 1, delta: 1 },
        },
        archiveUS: { observedAt, count: 0, reasonCounts: {}, samples: [], change: null },
        financialCurrency: null,
      } } : {}),
    },
  }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const holds = page.getByRole("region", { name: "品質檢查暫停項目" });
  const row = (name: string) => holds.getByRole("listitem").filter({ has: page.getByRole("heading", { name, exact: true }) });
  const tw = row("台股 K 線封存調整暫停");
  await expect(tw).toContainText("2 檔");
  await expect(tw).toContainText("較上次有效快照增加 1 檔");
  await expect(tw).toContainText("2330.TW（日 K 歷史不完整）");
  await expect(tw).not.toContainText("private detail");
  await expect(row("美股 K 線封存調整暫停")).toContainText("0 檔");
  await expect(row("美股財報幣別變更待確認或保留")).toContainText("未提供");
  await expect(page.locator('.data-status-summary').getByRole('status').filter({ hasText: /^新鮮度全部正常$/ })).toBeVisible();
  showHolds = false;
  await page.getByRole("button", { name: "重新載入狀態" }).click();
  await expect(holds.getByText("未提供", { exact: true })).toHaveCount(3);
  expect(requested.some(url => /\/report\/(universe\.json|financials\/index\.json)/.test(url))).toBe(false);
});

test("status stock links open financials or the chart for the exact listing", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2027-01-01T10:37:00Z"));
  await mockSite(page);
  const at = "2027-01-01T10:35:00Z";
  const gap = "SEC 有數字，但無法證明是同一種算法";
  const lane = (id: string, stuck: string[][]) => ({
    id, status: "ok", checkedOn: "2027-01-01", total: stuck.length, warnings: [],
    groups: { stuck: stuck.length, queued: 0, none: 0, complete: 0 },
    reasons: { stuck: stuck.length ? [[gap, stuck.length]] : [], queued: [], none: [] }, stuck,
  });
  const hold = (symbol: string, reason: string) => ({
    observedAt: at, count: 1, reasonCounts: { [reason]: 1 }, samples: [{ symbol, reason }], change: null,
  });
  await page.route("**/report/data-status.json", route => route.fulfill({ json: {
    version: 1, generatedAt: at, workflows: [], sources: [sources[0]],
    financialsAudit: { version: 1, checkedAt: at, lanes: [
      lane("us", [["AAPL", gap + " · 差 2026-09-30 單季基本每股盈餘"]]),
      lane("foreign", []),
      lane("tw", [["1259.TWO", "已存的數字和官方差超過 2%"]]),
    ] },
    statementCrossCheck: { version: 1, checkedAt: at, checks: [{
      id: "tw-official", label: "台股：全年營收、淨利和公開資訊觀測站不同",
      compared: 400, off: 11, alert: null,
      largest: [["1259.TWO", "2025 年營收不同"], ...Array.from({ length: 9 }, (_, i) => [
        String(2000 + i) + ".TW", "2025 年營收不同",
      ])],
    }] },
    heldInputs: {
      archiveTW: hold("1259.TWO", "incomplete-history"),
      financialCurrency: hold("TSM", "invalid-currency"),
    },
  } }));
  const backToStatus = async () => {
    await page.goBack();
    await expect(page).toHaveURL(/page=console&view=status/);
  };
  const audit = page.getByRole("region", { name: "財報完整度" });
  const comparison = page.getByRole("region", { name: "數字核對" });
  const holds = page.getByRole("region", { name: "品質檢查暫停項目" });
  const expectRoute = async (target: string, symbol: string) => {
    await expect.poll(() => {
      const params = new URL(page.url()).searchParams;
      return [params.get("page"), params.get("symbol")];
    }).toEqual([target, symbol]);
    await expect(page.locator(".site")).toHaveAttribute("data-page", target);
  };

  await page.goto("./?page=console&view=status");
  const stuck = audit.getByText("卡住的股票（1 檔）", { exact: true });
  await stuck.first().click();
  await expect(audit.getByText("SEC 有數字，但無法證明是同一種算法 · 差 2026/09/30 單季基本每股盈餘")).toBeVisible();
  await audit.getByRole("link", { name: "AAPL", exact: true }).click();
  await expectRoute("financials", "AAPL");

  await backToStatus();
  await stuck.last().click();
  await audit.getByRole("link", { name: "1259.TWO", exact: true }).click();
  await expectRoute("financials", "1259.TWO");

  await backToStatus();
  await comparison.getByText("市值最大的 10 檔", { exact: true }).click();
  await comparison.getByRole("link", { name: "1259.TWO", exact: true }).click();
  await expectRoute("financials", "1259.TWO");

  await backToStatus();
  await holds.getByRole("link", { name: "1259.TWO", exact: true }).click();
  await expectRoute("chart", "1259.TWO");

  await backToStatus();
  const currencySample = holds.getByRole("link", { name: "TSM", exact: true });
  // The status page restores its scroll under a sticky header on browser Back.
  await currencySample.evaluate(link => link.scrollIntoView({ block: "center" }));
  await currencySample.click();
  await expectRoute("financials", "TSM");
});

test("archive health compares the observed flat fraction with its own historical baseline", async ({ page }) => {
  await mockSite(page);
  const baseline = { start: "2026-07-13", through: "2026-11-06", sessions: 80, rate: 0.0138 };
  const metric = (value: number, threshold: number) => ({
    value, threshold, state: value > threshold ? "warning" : "ok", reason: null,
  });
  let ratio = { ...metric(0.0121, 0.0207), baseline } as {
    value: number; threshold: number | null; state: string; reason: string | null;
    baseline: Omit<typeof baseline, "rate"> & { rate: number | null };
  };
  await page.route("**/report/data-status.json", (route) => route.fulfill({ json: {
    ...payload, generatedAt: "2026-12-05T06:00:00Z",
    archiveHealth: {
      version: 1, market: "TW", observedAt: "2026-12-05T06:00:00Z",
      window: { start: "2026-11-09", through: "2026-12-04", sessions: 20 },
      metrics: {
        splitCandidates: metric(1, 3), badSegments: metric(0, 0), missingSymbols: metric(2, 20),
        noTradeFlatFraction: ratio,
      },
      missingIndexedFiles: 0, knownVolumeRows: 44_225, flatZeroRows: 537,
    },
  } }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const panel = page.getByRole("region", { name: "台股 K 線封存健康" });
  const row = panel.getByRole("listitem").filter({ hasText: "無成交平線比例" });
  const reload = page.getByRole("button", { name: "重新載入狀態" });
  await expect(row).toContainText("目前 1.21% / 基準 1.38%");
  await expect(row).toContainText("基準區間：2026-07-13 至 2026-11-06");
  await expect(row).not.toContainText("超過警示門檻");
  ratio = { ...metric(0.025, 0.0207), baseline };
  await reload.click();
  await expect(row).toContainText("超過警示門檻 2.07%");
  ratio = { ...ratio, threshold: null, state: "unavailable", reason: "baseline-coverage-unavailable",
    baseline: { ...baseline, rate: null } };
  await reload.click();
  await expect(row).toContainText("目前 2.5% / 基準 無法判定");
  await expect(row).toContainText("歷史封存檔案缺少或無法驗證");
  await expect(row).not.toContainText("超過警示門檻");
});

test("stock digest reports the outcome independently from source freshness", async ({ page }) => {
  await mockSite(page);
  let stockDigest: Record<string, string | null> | null = {
    status: "kept", checkedAt: "2026-10-29T00:00:00Z",
    artifactGeneratedAt: "2026-10-28T00:00:00Z", reason: "invalid-input",
  };
  await page.route("**/report/data-status.json", route => route.fulfill({
    json: { ...payload, sources: [sources[0]], artifactOutcomes: { stockDigest } },
  }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const outcome = page.getByRole("region", { name: "個股摘要產出結果" });
  await expect(outcome).toContainText("本次更新失敗，保留上次有效資料");
  await expect(outcome).toContainText("可用資料產出於 2026/10/28 08:00");
  await expect(page.locator('.data-status-summary').getByRole('status').filter({ hasText: /^新鮮度全部正常$/ })).toBeVisible();
  const reload = page.getByRole("button", { name: "重新載入狀態" });

  stockDigest = { ...stockDigest, status: "refused", artifactGeneratedAt: null };
  await reload.click();
  await expect(outcome).toContainText("本次拒絕發布，未確認有可用的舊資料");
  await expect(outcome.getByText(/可用資料產出於/)).toHaveCount(0);

  stockDigest = { ...stockDigest, status: "unchanged", artifactGeneratedAt: "2026-10-28T00:00:00Z", reason: null };
  await reload.click();
  await expect(outcome).toContainText("驗證通過，內容未變");
  await expect(page.locator('.data-status-summary').getByRole('status').filter({ hasText: /^全部正常$/ })).toBeVisible();

  stockDigest = null;
  await reload.click();
  await expect(outcome).toContainText("無法確認本次產出結果");
  await expect(page.locator('.data-status-summary').getByRole('status').filter({ hasText: /^新鮮度全部正常$/ })).toBeVisible();
});

test("quarterly calibration before its first tick is not a failed or missing run", async ({ page }) => {
  await mockSite(page);
  const workflow = {
    file: "breadth-calibration.yml",
    name: "市場寬度參數校準",
    status: "not_due",
    reason: "尚未到首次排程（下次 2027-01-01）",
    conclusion: null,
    startedAt: null,
    updatedAt: null,
    url: "https://github.com/wudn9922/my-stock-screener/actions/workflows/breadth-calibration.yml",
    cadence: {
      cron: ["0 8 1 1,4,7,10 *"], expectedIntervalMinutes: 132480,
      lastSuccessAt: null, status: "not_due",
    },
  };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, workflows: [workflow] } }));
  await page.goto("./?page=console&view=status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  const pending = panel.getByRole("listitem").filter({ has: page.getByRole("link", { name: "市場寬度參數校準 ↗" }) });
  await expect(pending).toContainText("尚未到首次排程（下次 2027-01-01）");
  await expect(pending).not.toContainText(/無法取得|缺少成功執行|沒有執行紀錄|最近成功/);
  await expect(pending.locator(".data-status-badge")).toHaveClass(/\bis-not_expected\b/);
  await expect(pending).toContainText("等待排程");
});

test("a missed Saturday publication appears in health totals, not as an unknown run", async ({ page }) => {
  await mockSite(page);
  await page.clock.setFixedTime(new Date("2026-12-20T10:00:00Z"));
  const run = {
    file: "schedule-us-saturday.yml", name: "週六美股報告", status: "late",
    conclusion: null, startedAt: null, updatedAt: null,
    url: "https://github.com/wudn9922/my-stock-screener/actions/workflows/schedule-us-saturday.yml",
    reason: "2026-12-19 08:47 UTC 時段逾期／未執行（預覽不算交付）",
  };
  await page.route("**/report/data-status.json", route =>
    route.fulfill({ json: { ...payload, generatedAt: "2026-12-20T09:30:00Z", sources: [sources[0]], workflows: [run] } }));
  await page.goto("./?page=console");
  await openConsoleSection(page, "status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  await expect(panel.getByRole("status")).toContainText("1 項延遲・0 項過期・0 項缺少");
  await expect(panel).toContainText("正常 1／共 2 項");
  await expect(panel.getByText("上週六未交付", { exact: true })).toHaveClass(/\bis-late\b/);
  await expect(panel).toContainText("外部排程未觸發、GitHub cron 未跑");
  await expect(panel).toContainText(run.reason.replace("08:47 UTC","16:47 台北時間"));
});

test("current SEC radar with refresh failure is not expired or healthy", async ({ page }) => {
  await mockSite(page);
  const radar = { ...sources[1], id: "sec-radar", name: "SEC 雷達", market: "US",
    status: "retained", expectedDate: "2026-12-11", dataDate: "2026-12-11", lagTradingDays: 0,
    reason: "本次更新失敗，沿用有效資料。" };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, sources: [radar] } }));
  await page.goto("./?page=console&view=status");
  await expect(page.locator(".data-status-source .data-status-badge")).toHaveText("更新失敗、資料仍有效");
  await expect(page.locator(".data-status-summary")).toContainText("1 項更新失敗但仍有效・0 項延遲・0 項過期");
});

test("status distinguishes exact report publication, quarterly capture and US quote agreement", async ({ page }) => {
  await mockSite(page);
  const run = { ...payload.workflows[0]!, conclusion: "success" };
  const report = { ...sources[0]!, id: "report", name: "每日報告", generatedAt: "2026-10-27T09:30:00Z" };
  const finmind = { ...sources[0]!, id: "tw-finmind", name: "台股財報（FinMind）" };
  const us = { ...sources[0]!, id: "universe-us", name: "全市場美股（收盤差異警示 13/37）", market: "US" };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, sources: [report, finmind, us], workflows: [run] } }));
  await page.goto("./?page=console&view=status");
  const panel = page.getByRole("region", { name: "資料狀態", exact: true });
  await expect(panel.getByText(/最近執行成功，但未見新版每日報告/)).toBeVisible();
  await expect(panel.getByText("資料日期正常 · 比對注意")).toBeVisible();
  const quarter = panel.locator(".data-status-source").filter({ hasText: "台股財報（FinMind）" });
  await quarter.locator("summary").click();
  await expect(quarter).toContainText("季度資料；此處為擷取覆蓋狀態，不是最新財報季度。");
});

test("FinMind shows the latest usable quarter instead of an old fetch day", async ({ page }) => {
  await mockSite(page);
  const finmind = {
    ...sources[0]!, id: "tw-finmind", name: "台股財報（FinMind）", dataDate: "2026-09-30",
    dataSeason: "2026Q3", expectedDate: "2026-09-30", generatedAt: null, lagTradingDays: null,
    reason: "應有 2026 年第 3 季；已達 1,987/1,987 檔（正常門檻 98%）。",
  };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, sources: [finmind] } }));
  await page.goto("./?page=console&view=status");
  const quarter = page.locator(".data-status-source").filter({ hasText: "台股財報（FinMind）" });
  await expect(quarter.locator("summary")).toContainText("資料季別 2026 年第 3 季");
  await expect(quarter.locator("summary")).not.toContainText("2026-09-30");
  await quarter.locator("summary").click();
  await expect(quarter).toContainText("已達 1,987/1,987 檔");
  await expect(quarter).not.toContainText("不是最新財報季度");
});

test("reports its own check and gives the Taipei cutoff and run link for older running snapshots", async ({ page }) => {
  await mockSite(page);
  await page.clock.setFixedTime(new Date("2026-12-15T10:20:00Z"));
  const checkedAt = "2026-12-15T09:36:00Z";
  const ref = (id: number) => `https://github.com/wudn9922/my-stock-screener/actions/runs/${id}`;
  await page.route("**/report/data-status.json", route => route.fulfill({ json: {
    ...payload, generatedAt: checkedAt,
    workflows: [
      { file: "data-status.yml", name: "資料狀態", status: "self_check", conclusion: null, startedAt: checkedAt, updatedAt: checkedAt, url: ref(200) },
      { file: "universe-full.yml", name: "全市場資料", status: "in_progress", conclusion: null, startedAt: checkedAt, updatedAt: checkedAt, url: ref(201) },
      { file: "insider-buys-us.yml", name: "美股內部人買進", status: "completed", conclusion: "success", startedAt: checkedAt, updatedAt: checkedAt, url: ref(202),
        delivery: { status: "not_configured", lastDispatchAt: null, lastReceiptSlot: null, missingSlots: [] } },
    ],
  } }));
  await page.goto("./?page=console&view=status");
  const checks = page.getByRole("region", { name: "工作流程執行結果" });
  const self = checks.locator("li").filter({ hasText: "資料狀態" });
  await expect(self).toContainText("本次檢查");
  await expect(self).not.toContainText("執行中");
  const universe = checks.locator("li").filter({ hasText: "全市場資料" });
  await expect(universe).toContainText("執行中（狀態截至 17:36，可能已完成）");
  await expect(universe.getByRole("link")).toHaveAttribute("href", ref(201));
  await expect(checks.locator("li").filter({ hasText: "美股內部人買進" })).toContainText("未設定外部觸發，或尚未收到首次觸發");
});

test("insider dispatch arrival does not claim a successful publication receipt", async ({ page }) => {
  await mockSite(page);
  const dispatch = "2026-12-16T08:13:02Z";
  let receipt: string | null = null;
  await page.route("**/report/data-status.json", route => route.fulfill({ json: {
    ...payload,
    workflows: [{
      file: "insider-buys-us.yml", name: "美股內部人買進", status: "completed", conclusion: "failure",
      startedAt: dispatch, updatedAt: dispatch,
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/222",
      delivery: { status: "ok", lastDispatchAt: dispatch, lastReceiptSlot: receipt, missingSlots: [] },
    }],
  } }));
  await page.goto("./?page=console&view=status");
  const delivery = page.locator(".data-status-run").filter({ hasText: "美股內部人買進" }).locator(".data-status-delivery");
  await expect(delivery).toContainText("已收到外部觸發");
  await expect(delivery).toContainText("尚未收到成功收據");
  await expect(delivery).not.toContainText("最近收據時段");
  receipt = "2026-12-16T08:13:00Z";
  await page.getByRole("button", { name: "重新載入狀態", exact: true }).click();
  await expect(delivery).toContainText("最近收據時段 2026/12/16");
  await expect(delivery).not.toContainText("尚未收到成功收據");
});

test('C10: a missing optional nightly report is not requested on every navigation', async ({ page }) => {
  await mockSite(page);
  let attempts = 0;
  await page.route('**/report/nightly-market-slices.json', route => {
    attempts += 1;
    return route.fulfill({ status: 404 });
  });
  await page.goto('./?page=markets&market=tw');
  await expect(page.getByRole('region', { name: '市場寬度' })).toBeVisible();
  await expect.poll(() => attempts).toBe(1);
  const documentStart = await page.evaluate(() => performance.timeOrigin);
  const nav = page.getByRole('navigation').filter({
    has: page.getByRole('button', { name: '市場', exact: true }),
  }).first();
  await nav.getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.getByTestId('stock-tab-analysis')).toBeVisible();
  await page.getByTestId('stock-tab-analysis').click();
  await page.getByTestId('stock-tab-research').click();
  await expect(page.getByRole('region', { name: '研究', exact: true })).toBeVisible();
  await nav.getByRole('button', { name: '市場', exact: true }).click();
  await expect(page.getByRole('region', { name: '市場寬度' })).toBeVisible();
  expect(await page.evaluate(() => performance.timeOrigin)).toBe(documentStart);
  expect(attempts).toBe(1);
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length })))
    .toEqual({ local: 0, session: 0 });

  // A browser reload starts a new document: it must not recover any cached
  // negative receipt from disk, even in the same tab's sessionStorage.
  await page.reload();
  await expect(page.getByRole('region', { name: '市場寬度' })).toBeVisible();
  await expect.poll(() => attempts).toBe(2);
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length })))
    .toEqual({ local: 0, session: 0 });
});


test("extended-price delays follow the snapshot session even after the viewer crosses the boundary", async ({ page }) => {
  const before = new Date("2026-12-15T13:49:00Z"); // Taipei 21:49 (US premarket)
  const later = Date.parse("2026-12-15T15:42:00Z"); // Taipei 23:42 (US regular hours)
  await page.clock.install({ time: before });
  await mockSite(page);
  await page.route("**/report/market-calendar.json", route => route.fulfill({
    contentType: "application/json",
    body: readFileSync(new URL("../tests/fixtures/market-calendar.json", import.meta.url), "utf8"),
  }));
  const extended = { ...sources[1], id: "extended-quotes", name: "美股延長盤報價",
    dataDate: "2026-12-14", generatedAt: "2026-12-15T13:45:00Z", expectedDate: "2026-12-15" };
  const signal = { ...sources[0], id: "signal-prices-tw", name: "台股訊號績效所需價格",
    dataDate: "2026-12-15", expectedDate: "2026-12-14" };
  let generatedAt = "2026-12-15T13:46:00Z";
  await page.route("**/report/data-status.json", route => route.fulfill({
    json: { ...payload, generatedAt, sources: [extended, signal], workflows: [] },
  }));
  await page.goto("./?page=console&view=status");
  await openConsoleSection(page, "status");
  const row = page.locator(".data-status-source").filter({ has: page.getByText(extended.name, { exact: true }) });
  await expect(row.locator(".data-status-badge")).toHaveText("延遲");
  await page.clock.fastForward(later - before.getTime());
  await expect(row.locator(".data-status-badge")).toHaveText("延遲");
  await expect(page.locator(".data-status-summary")).toContainText("1 項延遲");
  generatedAt = "2026-12-15T15:40:00Z";
  await page.getByRole("button", { name: "重新載入狀態" }).click();
  await expect(page.locator(".data-status-summary")).toContainText("正常 1／共 1 項");
  await expect(row.locator(".data-status-badge")).toHaveText("非延長盤");
  await row.locator("summary").click();
  await expect(row).toContainText("上次檢查：延遲");
  await expect(row).toContainText("21:45");
  const price = page.locator(".data-status-source").filter({ has: page.getByText(signal.name, { exact: true }) });
  await price.locator("summary").click();
  await expect(price).toContainText("依排程至少應有 2026-12-14 · 已有更新資料");
});

test("Taipei daytime keeps stale and retained extended quotes in the summary", async ({ page }) => {
  await page.clock.install({ time: new Date("2026-12-16T06:00:00Z") }); // 14:00 Taipei
  await mockSite(page);
  await page.route("**/report/market-calendar.json", route => route.fulfill({
    contentType: "application/json",
    body: readFileSync(new URL("../tests/fixtures/market-calendar.json", import.meta.url), "utf8"),
  }));
  const extended = { ...sources[1], id: "extended-quotes", name: "美股延長盤報價",
    status: "stale", dataDate: "2026-12-10", expectedDate: "2026-12-15", lagTradingDays: 3 };
  await page.route("**/report/data-status.json", route => route.fulfill({
    json: { ...payload, generatedAt: "2026-12-16T05:42:00Z", sources: [sources[0], extended], workflows: [] },
  }));
  await page.goto("./?page=console&view=status");
  await openConsoleSection(page, "status");
  const row = page.locator(".data-status-source").filter({ hasText: extended.name });
  const summary = page.locator(".data-status-summary");
  await expect(row.locator(".data-status-badge")).toHaveText("過期");
  await expect(summary).toContainText("1 項過期");
  await expect(summary).toContainText("正常 1／共 2 項");
  Object.assign(extended, { status: "retained", dataDate: "2026-12-15", lagTradingDays: 0 });
  await page.getByRole("button", { name: "重新載入狀態" }).click();
  await expect(row.locator(".data-status-badge")).toHaveText("更新失敗、資料仍有效");
  await expect(summary).toContainText("1 項更新失敗但仍有效");
  await expect(summary).toContainText("正常 1／共 2 項");
});

test("the incident's archived coverage row surfaces both markets and its actual audit time", async ({ page }) => {
  const incident = JSON.parse(readFileSync(new URL("../../tests/fixtures/archive-holds-20261223.json", import.meta.url), "utf8"));
  await page.clock.setFixedTime(new Date(incident.checkedAt));
  await mockSite(page);
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, generatedAt: incident.checkedAt,
    sources: [incident.expectedRow], workflows: [] } }));
  await page.goto("./?page=console&view=status");
  const row = page.locator(".data-status-source").filter({ hasText: "K 線暫停更新" });
  await expect(row.locator("summary")).toContainText("延遲");
  await expect(row.locator("summary")).toContainText("查核時間");
  await row.locator("summary").click();
  await expect(row).toContainText("台股 41 檔（自首次記錄暫停起，已知最久 12 個交易日）");
  await expect(row).toContainText("美股 387 檔（自首次記錄暫停起，已知最久 13 個交易日）");
  await expect(row).not.toContainText(/資料日 未提供|應更新至無法判定|落後 未知 個交易日/);
  await expect(page.locator(".data-status-summary")).toContainText("1 項延遲");
});

test("current but incomplete filings have their own total and yellow badge", async ({ page }) => {
  await mockSite(page);
  const source = { ...sources[0], id: "us-insider-buys", name: "美股內部人買進", market: "US",
    dataDate: "2026-12-28", expectedDate: "2026-12-24", lagTradingDays: 0, status: "partial",
    reason: "部分 Form 4 申報尚未取得（已知缺 3 筆）" };
  await page.route("**/report/data-status.json", route => route.fulfill({ json: { ...payload, sources: [source], workflows: [] } }));
  await page.goto("./?page=console&view=status");
  await expect(page.locator(".data-status-summary-label")).toHaveText("1 項部分缺漏・0 項延遲・0 項過期・0 項缺少");
  const row = page.locator(".data-status-source").filter({ hasText: source.name });
  await expect(row.locator(".is-partial")).toHaveText("部分缺漏");
  await row.locator("summary").click();
  await expect(row.getByText(source.reason)).toBeVisible();
});
