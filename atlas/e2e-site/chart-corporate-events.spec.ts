import { expect, type Page } from "@playwright/test";
import { test } from "../e2e-support/test";
import { mockMarketLogin } from "./account-fixture";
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
  await expect(denseGroup.locator("i")).toHaveCSS("width", "4px");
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
          new Date(date * 1000).toISOString().slice(0, 10) +
            " 除息 " +
            (i + 0.756).toFixed(2) +
            " TWD",
      ),
    ).toBe(true);
  await expect(rail.getByRole("status")).toHaveText(parts.join("；"));
  const group = rail.getByRole("button", { name: clusterName!, exact: true });
  await group.press("Escape");
  await expect(rail.getByRole("status")).toBeHidden();
  const barBox = (await page.getByTestId("chart").boundingBox())!;
  expect((await group.boundingBox())!.y).toBeGreaterThanOrEqual(
    barBox.y + barBox.height - 1,
  );
  const boxes = await rail.getByRole("button").evaluateAll((els) =>
    els
      .map((e) => e.getBoundingClientRect())
      .sort((a, b) => a.x - b.x)
      .map((r) => [r.left, r.right]),
  );
  boxes
    .slice(1)
    .forEach((b, i) => expect(b[0]!).toBeGreaterThan(boxes[i]![1]!));
  for (
    let i = 0;
    i < 16 && !(await rail.locator("[data-density=full]").count());
    i++
  )
    await zoom(page, "放大圖表");
  await expect(rail.locator("[data-density=full]").first()).toContainText(
    /除息 \d+\.76/,
  );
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
    new Date(date * 1000).toISOString().slice(0, 10);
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
