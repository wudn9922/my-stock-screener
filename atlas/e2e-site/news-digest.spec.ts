import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';

// The digest is collapsed by default; open it before reading its contents.
const openNews = (page: Page) => page.getByRole('region', { name: '華爾街新聞' }).getByRole('button', { name: /^華爾街新聞/ }).click();

test('news digest renders text, expands screenshot and switches history', async ({ page }, info) => {
  await mockSite(page);
  await page.clock.setFixedTime(new Date('2026-11-28T11:00:00Z'));
  const image = { source:'WSJ', file:'wsj-20261128-abc.jpg', snapshot:'2026-11-27T00:00:00Z', sentAt:'2026-11-28T00:00:00Z' };
  await page.route('**/report/news-digest.json', route => route.fulfill({json:{version:1,
    latest:{generatedAt:'2026-11-28T00:00:00Z',text:'<b>新聞原文</b>',screenshots:[image]},
    history:[{generatedAt:'2026-11-27T00:00:00Z',text:'前日新聞',screenshots:[]},null]}}));
  await page.route('**/news/*.jpg', route => route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="500"><rect width="300" height="500" fill="#ddd"/></svg>'}));
  await page.goto('./?page=markets&market=us');
  const card = page.getByRole('region',{name:'華爾街新聞'});
  const toggle = card.getByRole('button',{name:/^華爾街新聞/});
  // Collapsed by default, with the latest report time beside the title.
  await expect(toggle).toHaveAttribute('aria-expanded','false');
  await expect(toggle).toContainText('11/28');
  await expect(card.getByText('<b>新聞原文</b>',{exact:true})).toBeHidden();
  await openNews(page);
  await expect(toggle).toHaveAttribute('aria-expanded','true');
  await expect(card.getByText('<b>新聞原文</b>',{exact:true})).toBeVisible();
  await card.getByRole('button',{name:'WSJ 放大截圖'}).click();
  const viewer = page.getByRole('dialog',{name:'WSJ 新聞截圖'});
  await expect(viewer).toBeVisible();
  await viewer.getByRole('button',{name:'放大',exact:true}).click();
  await expect(viewer.getByText('150%')).toBeVisible();
  await viewer.getByRole('button',{name:'重設'}).click();
  await expect(viewer.getByText('100%')).toBeVisible();
  await viewer.getByRole('button',{name:'關閉'}).click();
  await card.getByLabel('歷史新聞').selectOption('2026-11-27T00:00:00Z');
  await expect(card.getByText('前日新聞')).toBeVisible();
  await card.getByLabel('歷史新聞').selectOption('2026-11-28T00:00:00Z');
  if (page.viewportSize()?.width === 390 && info.project.name.includes('webkit')) await card.screenshot({path:info.outputPath('news-digest-390.png')});
});

test('stale news separates the Wayback capture from the last successful publication', async ({ page }) => {
  await mockSite(page);
  await page.clock.setFixedTime(new Date('2026-12-13T15:00:00Z'));
  await page.route('**/report/news-digest.json', route => route.fulfill({ status: 404 }));
  await page.route('**/news/state.json', route => route.fulfill({ json: { version: 1, sources: {
    "Barron's": { file: 'docs/news/barrons-20261208-1b954817c785.jpg',
      snapshot: '2026-12-07T04:58:12Z', sentAt: '2026-12-08T09:30:54Z' },
  } } }));
  await page.route('**/news/*.jpg', route => route.fulfill({contentType: 'image/svg+xml',
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="200"/>'}));
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region', { name: '華爾街新聞' });
  await expect(card.getByRole('list', { name: '暫無可用的新聞截圖' }))
    .toContainText(/快照 2026\/12\/7.*超過 36 小時，已隱藏截圖.*上次成功發布 2026\/12\/8/);
  await expect(card.getByRole('button', { name: /放大截圖/ })).toHaveCount(0);
  await expect(card.getByRole('img')).toHaveCount(0);
});
