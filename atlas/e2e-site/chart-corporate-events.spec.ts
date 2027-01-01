import { expect, type Page } from "@playwright/test";
import { test } from "../e2e-support/test";
import { mockDeviceAccount, mockMarketLogin } from "./account-fixture";
import { dailyBars, mockSite, weeklyBars, yahooChart } from "./mocks";

async function zoom(page: Page, name: string) {
  const button = page.getByRole("button", { name, exact: true });
  if (!(await button.first().isVisible()))
    await page.getByRole("button", { name: "繪圖工具", exact: true }).click();
  // setVisibleLogicalRange and the corporate-event rail paint run on separate
  // animation frames. Observe the new marker positions before issuing another zoom.
  const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
  const positions = () =>
    rail.getByRole("button").evaluateAll((buttons) =>
      buttons.map((b) => (b as HTMLElement).style.left),
    );
  const before = await positions();
  await button.filter({ visible: true }).first().click();
  await expect.poll(positions).not.toEqual(before);
}
test("dense dividend history shrinks on zoom-out, retains every clustered date and amount, then expands", async ({
  page,
}) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const dates = dailyBars("2330.TW")
    .filter((_, i) => i % 12 === 0)
    .map((bar) => bar.time);
  await page.route(
    "https://edge.test/functions/v1/market-chart**",
    async (route) => {
      const params = new URL(route.request().url()).searchParams;
      if (params.get("symbol") !== "2330.TW" || params.has("quotes"))
        return route.fallback();
      const raw = yahooChart("2330.TW", params.get("interval") || "1d");
      Object.assign(raw.chart.result[0]!, {
        events: {
          dividends: Object.fromEntries(
            dates.map((date, i) => [
              date,
              { date, amount: i + 0.756, currency: "TWD" },
            ]),
          ),
        },
      });
      await route.fulfill({ json: raw });
    },
  );
  await page.goto("./?page=chart&symbol=2330.TW&tf=1D");
  const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
  await expect(rail.getByRole("button").first()).toBeVisible();
  const compact = (page.viewportSize()?.width ?? 1440) <= 480;
  if (compact) {
    await expect(rail).toHaveAttribute("data-compact", "");
    await expect(rail.locator("[data-density=dot] i").first()).toHaveCSS("width", "5px");
    await expect(rail.locator("[data-density=full]")).toHaveCount(0);
  } else {
    for (
      let i = 0;
      i < 8 && !(await rail.locator("[data-density=full]").count());
      i++
    )
      await zoom(page, "放大圖表");
    await expect(rail.locator("[data-density=full] i").first()).toHaveCSS(
      "width",
      "8px",
    );
  }
  for (
    let i = 0;
    i < 16 &&
    !(await rail.locator('[data-density=dot][aria-label*="；"]').count());
    i++
  )
    await zoom(page, "縮小圖表");
  // A resize/range repaint can regroup dates between observation and click.
  // Read the hit in the capture phase, independently of the app's tooltip.
  const denseGroup = rail
    .locator('button[data-density=dot][aria-label*="；"]')
    .first();
  await expect(denseGroup.locator("i")).toHaveCSS("width", compact ? "5px" : "4px");
  await rail.evaluate((el) => {
    el.addEventListener(
      "click",
      (event) => {
        const hit =
          event.target instanceof Element
            ? event.target.closest("button")
            : null;
        if (event.isTrusted && hit?.dataset.density === "dot")
          el.dataset.clickedCluster = hit.getAttribute("aria-label") ?? "";
      },
      { capture: true, once: true },
    );
  });
  await denseGroup.click();
  const clusterName = await rail.getAttribute("data-clicked-cluster");
  expect(clusterName).toBeTruthy();
  const parts = clusterName!.split("；");
  expect(parts.length).toBeGreaterThan(1);
  for (const part of parts)
    expect(
      dates.some(
        (date, i) =>
          part ===
          new Date(date * 1000).toISOString().slice(0, 10).replaceAll("-", "/") +
            " 除息 " +
            (i + 0.756).toFixed(2) +
            " TWD",
      ),
    ).toBe(true);
  await expect(rail.getByRole("status")).toHaveText(parts.join("；"));
  const group = rail.getByRole("button", { name: clusterName!, exact: true });
  await group.press("Escape");
  await expect(rail.getByRole("status")).toBeHidden();
  const markerBox = (await group.boundingBox())!;
  const chart = page.getByTestId('chart');
  const pricePane = (await chart.locator('.tv-lightweight-charts tr').first().boundingBox())!;
  const axis = (await chart.locator('.tv-lightweight-charts tr').last().boundingBox())!;
  const logo = await chart.locator('#tv-attr-logo').boundingBox();
  const lifted = logo && markerBox.x < logo.x + logo.width && markerBox.x + markerBox.width > logo.x && logo.y < pricePane.y + pricePane.height;
  const bottom = lifted ? Math.min(logo.y - 2, pricePane.y + pricePane.height) : pricePane.y + pricePane.height;
  expect(markerBox.y).toBeGreaterThanOrEqual(bottom - 27);
  expect(markerBox.y + markerBox.height).toBeLessThanOrEqual(bottom + 1);
  expect(markerBox.y + markerBox.height).toBeLessThanOrEqual(pricePane.y + pricePane.height + 1);
  expect(markerBox.y + markerBox.height).toBeLessThanOrEqual(axis.y + 1);
  await expect(page.locator('.chart-plot-frame .corporate-event-rail')).toHaveCSS('position','absolute');
  const boxes = await rail.getByRole("button").evaluateAll((els) =>
    els
      .map((e) => e.getBoundingClientRect())
      .sort((a, b) => a.x - b.x)
      .map((r) => [r.left, r.right]),
  );
  boxes
    .slice(1)
    .forEach((b, i) => expect(b[0]!).toBeGreaterThan(boxes[i]![1]!));
  if (compact) {
    await zoom(page, "放大圖表");
    await expect(rail.locator("[data-density=full]")).toHaveCount(0);
    await expect(rail.getByRole("button").first()).toHaveAccessibleName(/除息 \d+\.76/);
  } else {
    for (
      let i = 0;
      i < 16 && !(await rail.locator("[data-density=full]").count());
      i++
    )
      await zoom(page, "放大圖表");
    await expect(rail.locator("[data-density=full]").first()).toContainText(
      /除息 \d+\.76/,
    );
  }
});

test("five years of frequent distributions stay readable on the weekly chart with the original ex-dates", async ({
  page,
}) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const dates = weeklyBars("2330.TW")
    .slice(-260)
    .filter((_, i) => i % 4 === 0)
    .map((monday) => monday.time + 3 * 86400); // Thursday distributions, chart bars start on Monday.
  await page.route(
    "https://edge.test/functions/v1/market-chart**",
    async (route) => {
      const params = new URL(route.request().url()).searchParams;
      if (params.get("symbol") !== "2330.TW" || params.has("quotes"))
        return route.fallback();
      const raw = yahooChart("2330.TW", params.get("interval") || "1d");
      Object.assign(raw.chart.result[0]!, {
        events: {
          dividends: Object.fromEntries(
            dates.map((date) => [date, { date, currency: "TWD", amount: 2.5 }]),
          ),
        },
      });
      await route.fulfill({ json: raw });
    },
  );
  await page.goto("./?page=chart&symbol=2330.TW&tf=1W");
  const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
  await expect(rail.getByRole("button").first()).toBeVisible();
  const sourceDay = (date: number) =>
    new Date(date * 1000).toISOString().slice(0, 10).replaceAll("-", "/");
  const first = rail.getByRole("button", {
    name: new RegExp(sourceDay(dates[0]!)),
  });
  for (let i = 0; i < 15 && !(await first.count()); i++)
    await zoom(page, "縮小圖表");
  await expect(first).toBeVisible();
  const visible = (
    await rail
      .getByRole("button")
      .evaluateAll((buttons) =>
        buttons.map((b) => b.getAttribute("aria-label")),
      )
  ).join("；");
  for (const date of dates)
    expect(visible).toContain(sourceDay(date) + " 除息 2.50 TWD");
  await expect(rail.locator("button[data-density=full]")).toHaveCount(0);
  if (
    page.viewportSize()?.width === 390 &&
    test.info().project.name === "mobile-chromium"
  ) {
    await page.screenshot({
      path: test.info().outputPath("dense-dividends-390.png"),
      scale: "css",
    });
  }
});

test("compact NVDA dividend buttons open the full date and amount without clipping at phone widths", async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  // Shift the synthetic Thursday endpoint to 12/10, retaining weekdays.
  const shift = 9 * 7 * 86400;
  await page.route("https://edge.test/functions/v1/market-chart**", route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("symbol") !== "NVDA" || params.get("interval") !== "1d") return route.fallback();
    const raw = yahooChart("NVDA", "1d");
    const item = raw.chart.result[0]!;
    item.timestamp = item.timestamp.map(t => t + shift);
    item.meta.regularMarketTime += shift;
    const dates = [-117, -62, -7].map(index => item.timestamp.at(index)!);
    Object.assign(item, {
      events: { dividends: Object.fromEntries(dates.map(date => [date, { date, currency: "USD", amount: 0.25 }])) },
    });
    return route.fulfill({ json: raw });
  });
  for (const width of [390, 500]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("./?page=chart&symbol=NVDA&tf=1D");
    const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
    const button = rail.getByRole("button", { name: /2026\/12\/02 除息 0\.25/ });
    await expect(button).toBeVisible();
    await expect(rail.getByRole("button")).toHaveCount(3);
    const boxes = await rail.getByRole("button").evaluateAll(buttons => buttons.map(b => b.getBoundingClientRect().toJSON()));
    expect(boxes.every((box, i) => box.left >= (i ? boxes[i - 1].right : 0) && box.right <= width)).toBe(true);
    await button.click();
    const detail = rail.getByRole("status");
    await expect(detail).toBeVisible();
    await expect(detail).toContainText("2026/12/02 除息 0.25");
    expect(await detail.evaluate(el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
  }
});

test("the dividend view restores candles and averages, and drawing keeps it", async ({ page }, info) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const bars = dailyBars("2330.TW");
  const exDate = bars.at(-6)!.time, amount = bars.at(-7)!.close * 0.2;
  await page.route("https://edge.test/functions/v1/market-chart**", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("symbol") !== "2330.TW" || params.has("quotes")) return route.fallback();
    const raw = yahooChart("2330.TW", params.get("interval") || "1d");
    Object.assign(raw.chart.result[0]!, { events: { dividends: { [exDate]: { date: exDate, amount, currency: "TWD" } } } });
    await route.fulfill({ json: raw });
  });
  await page.goto("./?page=chart&symbol=2330.TW&tf=1D");
  const legend = page.locator(".chart-overlay");
  await expect(page.getByRole("group", { name: "除息與分割事件時間軸" }).getByRole("button")).toHaveCount(1);
  const average = legend.locator("[data-indicator-value]").first();
  const header = page.getByTestId("ohlc-header");
  await expect(average).toHaveText(/\d/);
  const traded = { average: await average.textContent(), header: await header.getAttribute("title") };
  const phone = (page.viewportSize()?.width ?? 1440) <= 480;
  const openPanel = async () => {
    const box = page.getByRole("checkbox", { name: "還原股利（K 線與均線）" });
    if (!(await box.isVisible())) await page.getByRole("button", { name: "管理指標", exact: true }).filter({ visible: true }).first().click();
    await expect(box).toBeVisible();
    return box;
  };
  await (await openPanel()).check();
  await page.screenshot({ path: info.outputPath("panel.png") });
  if (phone) await page.keyboard.press("Escape");
  await expect(page.getByTestId("dividend-view-tag")).toHaveText("還原股利");
  // Only the past moves: the latest candle is still the traded one, the average over the ex-date is lower.
  await expect(average).not.toHaveText(traded.average!);
  expect(parseFloat((await average.textContent())!.replaceAll(",", ""))).toBeLessThan(parseFloat(traded.average!.replaceAll(",", "")));
  await page.screenshot({ path: info.outputPath("restored.png") });
  await (await openPanel()).uncheck();
  await expect(average).toHaveText(traded.average!);
  await (await openPanel()).check();
  if (phone) await page.keyboard.press("Escape");
  await expect(page.getByTestId("dividend-view-tag")).toBeVisible();
  // Drawing keeps the restored chart; a price level is saved as the price the reader sees.
  await page.getByRole("button", { name: "繪圖工具", exact: true }).filter({ visible: true }).first().click();
  await page.getByRole("button", { name: "水平線", exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByTestId("dividend-view-tag")).toBeVisible();
  await expect(average).not.toHaveText(traded.average!);
});

test("a US chart opens with dividends restored and remembers when the reader turns it off", async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const exDate = Date.parse("2026-09-08T13:30:00Z") / 1000;
  await page.route("https://edge.test/functions/v1/market-chart**", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("symbol") !== "AAPL" || params.has("quotes")) return route.fallback();
    const raw = yahooChart("AAPL", params.get("interval") || "1d");
    Object.assign(raw.chart.result[0]!, { events: { dividends: { [exDate]: { date: exDate, amount: raw.chart.result[0]!.meta.regularMarketPrice / 20, currency: "USD" } } } });
    await route.fulfill({ json: raw });
  });
  await page.goto("./?page=chart&symbol=AAPL&tf=1D");
  const tag = page.getByTestId("dividend-view-tag");
  await expect(tag).toBeVisible();
  await expect(page.getByTestId("ohlc-header")).toContainText("C ");
  await page.screenshot({ path: info.outputPath("us-restored.png") });
  const box = page.getByRole("checkbox", { name: "還原股利（K 線與均線）" });
  if (!(await box.isVisible())) await page.getByRole("button", { name: "管理指標", exact: true }).filter({ visible: true }).first().click();
  await expect(box).toBeChecked();
  await page.screenshot({ path: info.outputPath("us-panel.png") });
  await box.uncheck();
  await expect(tag).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("ohlc-header")).toContainText("C ");
  await expect(page.getByRole("group", { name: "除息與分割事件時間軸" }).getByRole("button")).toHaveCount(1);
  await expect(tag).toHaveCount(0);
});

test("batch45 Taiwan ex-date exposes cash and stock distribution in the same marker", async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route("https://edge.test/functions/v1/market-chart**", (route) => {
    const params = new URL(route.request().url()).searchParams;
    const symbol = params.get("symbol");
    if (symbol !== "9933.TW" || params.has("quotes")) return route.fallback();
    const raw = yahooChart(symbol, params.get("interval") || "1d");
    const date = Date.parse("2026-09-08T01:00:00Z") / 1000;
    Object.assign(raw.chart.result[0]!, { events: {
      dividends: { [date]: { date, amount: 0.76, currency: "TWD" } },
      splits: { [date]: { date, numerator: 10190764, denominator: 10000000 } },
    } });
    return route.fulfill({ json: raw });
  });
  await page.goto("./?page=chart&symbol=9933.TW&tf=1D");
  const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
  const marker = rail.getByRole("button", { name: /除息 0\.76.*除權 配股約 1\.9%/ });
  await marker.click();
  const detail = rail.getByRole("status");
  await expect(detail).toHaveText("2026/09/08 除息 0.76 TWD；2026/09/08 除權 配股約 1.9%");
});

test("batch45 US stock splits remain splits with the unambiguous ratio", async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route("https://edge.test/functions/v1/market-chart**", (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("symbol") !== "NVDA" || params.has("quotes")) return route.fallback();
    const raw = yahooChart("NVDA", params.get("interval") || "1d");
    const date = Date.parse("2026-09-08T13:30:00Z") / 1000;
    Object.assign(raw.chart.result[0]!, { events: { splits: { [date]: { date, numerator: 2, denominator: 1 } } } });
    return route.fulfill({ json: raw });
  });
  await page.goto("./?page=chart&symbol=NVDA&tf=1D");
  const rail = page.getByRole("group", { name: "除息與分割事件時間軸" });
  await rail.getByRole("button", { name: "2026/09/08 分割 ×2", exact: true }).click();
  await expect(rail.getByRole("status")).toHaveText("2026/09/08 分割 ×2");
});
