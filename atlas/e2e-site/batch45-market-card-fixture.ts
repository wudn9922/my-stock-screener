import { createHash } from 'node:crypto';
import type { Locator, Page, TestInfo } from '@playwright/test';
import { settleLayout } from './layout';

const stage = 'before';

export async function fixedBatch45Phone(page: Page, info: TestInfo) {
  await page.clock.setFixedTime(new Date('2026-12-30T12:31:00Z'));
  if (info.project.name === 'mobile-chromium') await page.setViewportSize({ width: 390, height: 844 });
}

export async function captureBatch45(locator: Locator, page: Page, info: TestInfo, item: string) {
  if (info.project.name !== 'mobile-chromium') return;
  await settleLayout(page);
  const bytes = await locator.screenshot({ animations: 'disabled', scale: 'css' });
  const hash = createHash('sha256').update(bytes).digest('hex');
  const chunks = bytes.toString('base64').match(/.{1,4000}/g)!;
  console.log(`B45G4PNG ${stage} ${item} META ${chunks.length} ${hash}`);
  chunks.forEach((chunk, index) => console.log(`B45G4PNG ${stage} ${item} ${index} ${chunk}`));
}
