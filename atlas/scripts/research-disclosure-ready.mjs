// The financial statement and optional Taiwan cards settle before the smoke
// uses the stock navigation to open the dedicated volume view. Missing monthly
// data is legal; the old duplicate finance disclosure must not reappear.
export async function openVolumeForResearch(page, base, symbol) {
  const monthlyUrl = new URL('../report/tw-monthly-revenue.json', base).href;
  const taiwan = /\.(?:TW|TWO)$/.test(symbol);
  // Register before navigating: the fiscal data and monthly fetch run independently.
  const [monthly] = await Promise.all([
    taiwan ? page.waitForRequest(request => request.url() === monthlyUrl) : null,
    page.goto(base + '?page=financials&symbol=' + encodeURIComponent(symbol)),
  ]);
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
  const duplicate = page.locator('.financials-page-body').locator('details.data-research > summary')
    .filter({ hasText: /價量分析|SEC 8-K/ });
  if (await duplicate.count()) throw new Error('Volume analysis or SEC radar leaked into the financials tab');
  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  await volume.waitFor();
  return volume;
}
