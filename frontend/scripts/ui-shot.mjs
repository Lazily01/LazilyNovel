import { chromium } from 'playwright';

const BASE = 'http://localhost:5173/';
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

await page.goto(BASE, { waitUntil: 'networkidle', timeout: 30000 });
await page.waitForTimeout(1500);
await page.screenshot({ path: '../docs/reports/ui-home.png' });

const card = page.locator('button, a').filter({ hasText: /黄金时代|涅朵奇卡|许三观/ }).first();
await card.click();
await page.waitForTimeout(2500);
await page.screenshot({ path: '../docs/reports/ui-write.png' });

// 打开右侧栏（记忆/AI对话）
const expandBtn = page.locator('button[title="展开 AI 助手"]').first();
if (await expandBtn.count()) { await expandBtn.click(); await page.waitForTimeout(1200); }
await page.screenshot({ path: '../docs/reports/ui-write-panel.png' });

// 记忆 Tab
const memTab = page.locator('button').filter({ hasText: /^记忆$/ }).first();
if (await memTab.count()) { await memTab.click(); await page.waitForTimeout(1200); }
await page.screenshot({ path: '../docs/reports/ui-write-memory.png' });

// 设定页
const goSetting = page.locator('button').filter({ hasText: /去设定/ }).first();
if (await goSetting.count()) {
  await goSetting.click();
  await page.waitForTimeout(2500);
  await page.screenshot({ path: '../docs/reports/ui-analysis.png' });
}

await browser.close();
console.log('screenshots done');
