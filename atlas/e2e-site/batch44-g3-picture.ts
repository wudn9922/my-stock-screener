import { createHash } from 'node:crypto';
import type { Page, TestInfo } from '@playwright/test';

// Temporary transport for public, completely synthetic review fixtures when the
// worker cannot read Actions artifact ZIPs. Remove with the captured PNGs.
export async function batch44G3Picture(page: Page, info: TestInfo, name: string) {
  if (info.project.name !== 'desktop-chromium') return;
  const png = await page.screenshot({ path: info.outputPath(`${name}.png`), scale: 'css', animations: 'disabled' });
  const b64 = png.toString('base64');
  const chunks = b64.match(/.{1,720}/g) ?? [];
  console.log(`B44G3_PNG ${name} meta ${png.length} ${chunks.length} ${createHash('sha256').update(png).digest('hex')}`);
  for (const [i, chunk] of chunks.entries()) console.log(`B44G3_PNG ${name} part ${i} ${chunk}`);
}
