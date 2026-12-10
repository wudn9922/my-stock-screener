// The stock's research cards stay mounted while the financial statement and two
// Taiwan cards above them replace placeholders. Never send a coordinate click
// before those layout changes have finished. An absent optional dataset is OK.
export async function openVolumeForResearch(page, base, symbol) {
  const monthlyUrl = new URL('../report/tw-monthly-revenue.json', base).href;
  const taiwan = /\.(?:TW|TWO)$/.test(symbol);
  // Register before navigating: the fiscal data and monthly fetch run independently.
  const [monthly] = await Promise.all([
    taiwan ? page.waitForRequest(request => request.url() === monthlyUrl) : null,
    page.goto(base + '?page=financials&symbol=' + encodeURIComponent(symbol)),
  ]);
  const volume = page.locator('details.data-research').filter({
    has: page.locator(':scope > summary', { hasText: '價量分析' }),
  });
  // Non-OK and missing statements have a visible terminal page state, not .fin-folds.
  await page.locator('.financials-page-body > .fin-folds, .financials-page-body > .page-state').first().waitFor({ state: 'attached' });
  if (monthly) {
    // response() may be null for network failure; 404, invalid and empty payloads
    // also legally produce no monthly card. Wait for transport, not for a chart.
    const response = await monthly.response();
    if (response) await response.finished();
    await page.locator('.fin-chips-section[aria-busy="false"]').waitFor({ state: 'attached' });
  }
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  await volume.locator(':scope > summary').click();
  await volume.locator(':scope[open] > .research-content').waitFor();
  return volume;
}
