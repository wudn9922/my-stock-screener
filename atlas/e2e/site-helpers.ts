import { expect, type Page } from '@playwright/test';

/**
 * Shared navigation for the redesigned Atlas shell (global search, dock rail / bottom-sheet panels).
 * Labels are the user-facing Traditional Chinese names.
 */
export type WorkspacePanel = 'watchlist' | 'indicators' | 'drawings' | 'backtest' | 'alerts' | 'settings';
export const panelNames: Record<WorkspacePanel, string> = {
  watchlist: '圖表收藏',
  indicators: '指標',
  drawings: '畫線物件',
  backtest: '策略回測',
  alerts: '價格提醒',
  settings: '工作區設定',
};

export async function isMobileShell(page: Page): Promise<boolean> {
  return page.locator('.site-tabbar').isVisible();
}

/** Opens a workspace panel: the desktop dock, or the mobile/fullscreen bottom sheet. */
export async function openPanel(page: Page, panel: WorkspacePanel): Promise<void> {
  const name = panelNames[panel];
  const sheet = page.locator('.bottom-sheet');
  if (await sheet.isVisible()) {
    await sheet.getByRole('tab', { name, exact: true }).click();
    await expect(sheet.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true');
    return;
  }
  const dock = page.locator('.dock-rail').getByRole('button', { name, exact: true });
  if (await dock.isVisible()) {
    if ((await dock.getAttribute('aria-pressed')) !== 'true') await dock.click();
    await expect(dock).toHaveAttribute('aria-pressed', 'true');
    return;
  }
  const more = page.getByRole('button', { name: '更多面板', exact: true });
  if (!(await more.isVisible())) await openStockMenu(page);
  await more.click();
  await sheet.getByRole('tab', { name, exact: true }).click();
  await expect(sheet.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true');
}

/**
 * Phone/tablet chart header: 更新 K 線, 建議均線, 波動率, 資料說明, 全螢幕 and 更多面板 live in the 更多 (⋯) menu.
 * Opens it when the page shows one (desktop has no menu and is left as it is).
 */
export async function openStockMenu(page: Page): Promise<void> {
  // Either header has mounted once the symbol shows (the chart workspace loads lazily).
  await expect(page.getByTestId('active-symbol')).toBeVisible();
  const toggle = page.getByTestId('stock-more-toggle');
  if (!(await toggle.isVisible())) return;
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
}

/** Closes the 更多 (⋯) menu if it is open, so it no longer covers the page. */
export async function closeStockMenu(page: Page): Promise<void> {
  const toggle = page.getByTestId('stock-more-toggle');
  if ((await toggle.isVisible()) && (await toggle.getAttribute('aria-expanded')) === 'true') await toggle.click();
}

export async function closePanel(page: Page): Promise<void> {
  const close = page.getByRole('button', { name: '關閉面板', exact: true });
  if (await close.isVisible()) await close.click();
}

/**
 * Types into the global stock search (top bar on desktop, 搜尋 sheet on phones) and confirms.
 * Pass optionName when the test must wait for a particular keyboard-active option.
 */
export async function searchSymbol(page: Page, text: string, optionName?: RegExp): Promise<void> {
  await closePanel(page);
  if (await isMobileShell(page)) {
    const dialog = page.getByRole('dialog', { name: '搜尋股票' });
    const input = dialog.getByRole('combobox', { name: '搜尋股票' });
    if (!(await input.isVisible())) {
      const topSearch = page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true });
      if (await topSearch.isVisible()) await topSearch.click();
      else await page.getByRole('button', { name: /^切換股票（目前/ }).click();
    }
    await input.fill(text);
    const option = optionName
      ? dialog.getByRole('option', { name: optionName, selected: true })
      : page.locator('.search-results [role="option"]');
    await expect(option.first()).toBeVisible();
    await input.press('Enter');
    return;
  }
  const topbar = page.locator('.site-topbar');
  const input = topbar.getByRole('combobox', { name: '搜尋股票' });
  await input.fill(text);
  const option = optionName
    ? topbar.getByRole('option', { name: optionName, selected: true })
    : topbar.locator('.search-results [role="option"]');
  await expect(option.first()).toBeVisible();
  await input.press('Enter');
}

/** The data-source select lives in 工作區設定; this opens the panel, selects, and closes the sheet. */
export async function setProvider(page: Page, value: 'demo' | 'snapshot' | 'yahoo' | 'market'): Promise<void> {
  await openPanel(page, 'settings');
  await page.getByLabel('資料來源', { exact: true }).selectOption(value);
  await closePanel(page);
}

export async function expectProvider(page: Page, value: string): Promise<void> {
  await openPanel(page, 'settings');
  await expect(page.getByLabel('資料來源', { exact: true })).toHaveValue(value);
  await closePanel(page);
}

/** Clicks 匯出設定 (in 工作區設定) and returns the download. */
export async function exportSettings(page: Page) {
  await openPanel(page, 'settings');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: '匯出設定', exact: true }).click();
  const file = await download;
  await closePanel(page);
  return file;
}

export function saveState(page: Page) {
  return page.getByTestId('save-state');
}

/** Clicks 匯出設定 in 工作區設定 (start `page.waitForEvent('download')` first), then closes the sheet. */
export async function clickExport(page: Page): Promise<void> {
  await openPanel(page, 'settings');
  await page.getByRole('button', { name: '匯出設定', exact: true }).click();
  await closePanel(page);
}

export async function markerPixelCount(page: Page): Promise<number> {
  return page.getByTestId('chart').evaluate((host) => {
    // This reads only visible chart pixels; it does not inspect the chart engine or marker state.
    const markerColors = [
      [102, 219, 187], // public BUY/COVER marker color
      [240, 155, 170], // public EXIT/SELL marker color
    ];
    let count = 0;
    for (const canvas of host.querySelectorAll('canvas')) {
      const context = canvas.getContext('2d');
      if (!context || canvas.width === 0 || canvas.height === 0) continue;
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i + 3] < 150) continue;
        if (
          markerColors.some(
            ([red, green, blue]) =>
              Math.abs(pixels[i] - red) <= 12 &&
              Math.abs(pixels[i + 1] - green) <= 12 &&
              Math.abs(pixels[i + 2] - blue) <= 12,
          )
        )
          count++;
      }
    }
    return count;
  });
}
