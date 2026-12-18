async function settleResearchLayout(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
}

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
  await settleResearchLayout(page);
  const duplicate = page.locator('.financials-page-body').locator('details.data-research > summary')
    .filter({ hasText: /價量分析|SEC 8-K/ });
  if (await duplicate.count()) throw new Error('Volume analysis or SEC radar leaked into the financials tab');
  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  await volume.waitFor();
  return volume;
}

async function openResearchDetails(page, details, label) {
  const summary = details.locator(':scope > summary');
  await summary.waitFor({ state: 'visible' });
  await summary.scrollIntoViewIfNeeded();
  // Establish the post-scroll position before clicking a newly mounted nested
  // native summary. A completed click alone doesn't prove it changed state.
  await settleResearchLayout(page);
  if (await details.getAttribute('open') !== null)
    throw new Error(`Unexpected initial open state: ${label}`);
  await summary.click();
  await details.locator('xpath=self::details[@open]').waitFor({ state: 'visible' });
}

export async function openSecCoverageForResearch(page) {
  const research = page.getByRole('region', { name: '研究', exact: true });
  const sec = research.locator('details.data-research').filter({
    has: page.locator(':scope > summary', { hasText: 'SEC 8-K' }),
  });
  const note = sec.locator('details.research-note').filter({
    has: page.locator(':scope > summary', { hasText: /^查詢覆蓋與申報類型$/ }),
  });
  try {
    await openResearchDetails(page, sec, 'SEC 8-K');
    await openResearchDetails(page, note, '查詢覆蓋與申報類型');
    await note.getByText(/CIK 對應/).waitFor({ state: 'visible' });
  } catch (cause) {
    // Capture only local DOM states, never report data or request headers.
    const fields = await research.locator('details').evaluateAll(nodes => nodes
      .filter(node => /^(SEC 8-K|查詢覆蓋與申報類型)/.test(node.querySelector(':scope > summary')?.textContent?.trim() ?? ''))
      .map(node => ({ title: node.querySelector(':scope > summary').textContent.trim(), open: node.open,
        hiddenAncestors: [...(function* () {
          for (let parent = node.parentElement; parent; parent = parent.parentElement) {
            if (parent.hidden || parent.tagName === 'DETAILS' && !parent.open) yield parent.tagName;
          }
        })()],
      }))).catch(() => []);
    throw new Error('SEC research disclosures did not open: ' + JSON.stringify(fields), { cause });
  }
}
