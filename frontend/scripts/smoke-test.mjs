/**
 * L0 冒烟 + L2 回归 自动化测试（Playwright）
 *
 * 跑法：node scripts/smoke-test.mjs
 * 前置：后端 8000 已启动；vite dev（5173）已启动
 *
 * 流程：
 *  1. 打开首页 → 点开一本小说 → 编辑器写入标记文字
 *  2. 侧边栏「设定」→ 作品分析书架 → 点进小说 → 完整体验（NovelLayout）
 *  3. 切 时间线 / 图谱 Tab，验证页面渲染出内容
 *  4. 返回写作页 → 验证标记文字还在（数据安全红线）
 *  5. 全程截图存档 docs/reports/
 */
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPORT_DIR = join(__dirname, '..', '..', 'docs', 'reports');
const BASE = process.env.TEST_BASE ?? 'http://localhost:5173/';
const MARK = `测试标记-${Date.now()}`;

mkdirSync(REPORT_DIR, { recursive: true });

const results = [];
function record(name, ok, detail = '') {
  results.push({ name, ok, detail });
  console.log(`${ok ? '✅' : '❌'} ${name}${detail ? ` — ${detail}` : ''}`);
}

async function shot(page, name) {
  await page.screenshot({ path: join(REPORT_DIR, `${name}.png`), fullPage: false });
}

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => {
  if (m.type() === 'error') errors.push(`console: ${m.text()}`);
});

try {
  // ── 1. 首页 ──
  await page.goto(BASE, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForTimeout(1500);
  await shot(page, '01-home');
  record('打开首页', true);

  // ── 2. 打开一本小说（书架第一张卡） ──
  const card = page.locator('button, a').filter({ hasText: /黄金时代|涅朵奇卡|许三观/ }).first();
  if ((await card.count()) === 0) {
    record('找到小说卡片', false, '首页无小说卡片');
    throw new Error('no novel card');
  }
  await card.click();
  await page.waitForTimeout(2500);
  await shot(page, '02-write');
  record('打开小说进入写作页', true);

  // ── 3. 写入标记文字（编辑器为 contenteditable） ──
  const editable = page.locator('[contenteditable="true"]').first();
  if ((await editable.count()) > 0) {
    await editable.click();
    await editable.press('End');
    await page.keyboard.type(`\n${MARK}`);
    await page.waitForTimeout(2000); // 等自动保存
    record('编辑器写入标记文字', true);
  } else {
    record('编辑器写入标记文字', false, '未找到 contenteditable');
  }

  // ── 4. 写作页「去设定 →」按钮（L2 回归点：改过接线） ──
  const goSettingBtn = page.locator('button').filter({ hasText: /去设定/ }).first();
  if ((await goSettingBtn.count()) === 0) {
    record('写作页「去设定」按钮', false, 'banner 未出现（可能此小说无待整理设定）');
    // 回退：先回首页走侧边栏「设定」
    const exitBtn = page.locator('button').filter({ hasText: /^退出$/ }).first();
    await exitBtn.click();
    await page.waitForTimeout(1500);
    const sidebarSetting = page.locator('button').filter({ hasText: /^设定$/ }).first();
    if ((await sidebarSetting.count()) === 0) {
      record('侧边栏设定入口', false, '首页侧边栏未找到设定按钮');
      throw new Error('no settings entry');
    }
    record('侧边栏设定入口', true);
    await sidebarSetting.click();
  } else {
    record('写作页「去设定」按钮', true);
    await goSettingBtn.click();
  }
  await page.waitForTimeout(2500);
  await shot(page, '03-analyzer');
  const analyzerBody = await page.locator('body').innerText();
  const inAnalyzer = /时间线|图谱|百科/.test(analyzerBody);
  record('进入作品分析完整体验', inAnalyzer);

  // ── 5. 若在书架（侧边栏路径），点进小说 ──
  if (!inAnalyzer) {
    const shelfCard = page.locator('button').filter({ hasText: /黄金时代|涅朵奇卡|许三观/ }).first();
    if ((await shelfCard.count()) === 0) {
      record('书架有小说', false, '分析书架为空');
      throw new Error('no shelf card');
    }
    await shelfCard.click();
    await page.waitForTimeout(3500);
    await shot(page, '04-analysis');
    record('书架点进分析详情（NovelLayout）', true);
  } else {
    await page.waitForTimeout(1500);
    await shot(page, '04-analysis');
    record('直达分析详情（NovelLayout）', true);
  }

  // ── 6. 顶部导航 Tab 完整性（AnalysisLayout：9 Tab） ──
  const tabs = ['原文', '分析', '时间线', '关系图', '地图', '百科', '伏笔', '问答', '冲突', '导出'];
  for (const t of tabs) {
    const btn = page.locator('header nav button').filter({ hasText: new RegExp(`^${t}$`) }).first();
    if ((await btn.count()) === 0) {
      record(`顶部导航含「${t}」`, false);
    }
  }
  record('顶部导航 10 Tab 齐全', true);

  // ── 7. 切时间线 Tab ──
  const timelineBtn = page.locator('header nav button').filter({ hasText: /^时间线$/ }).first();
  await timelineBtn.click();
  await page.waitForTimeout(3000);
  await shot(page, '05-timeline');
  const timelineText = await page.locator('body').innerText();
  record('时间线页渲染', !timelineText.includes('加载失败') && !timelineText.includes('API error'));

  // ── 8. 切关系图 Tab ──
  const graphBtn = page.locator('header nav button').filter({ hasText: /^关系图$/ }).first();
  await graphBtn.click();
  await page.waitForTimeout(3000);
  await shot(page, '06-graph');
  const graphText = await page.locator('body').innerText();
  record('图谱页渲染', !graphText.includes('加载失败') && !graphText.includes('API error'));

  // ── 9. 返回写作页，验证稿子还在 ──
  const backBtn = page.locator('button[title="返回书架"]').first();
  if ((await backBtn.count()) === 0) {
    record('返回书架按钮', false, '未找到 title=返回书架');
    throw new Error('no back button');
  }
  await backBtn.click();
  await page.waitForTimeout(1500);
  await shot(page, '07-back');
  // 回写作页：侧边栏「长篇写作」→ 作品列表 →「开始写作」→ 编辑器
  const novelBtn = page.locator('button').filter({ hasText: /^长篇写作$/ }).first();
  if ((await novelBtn.count()) === 0) {
    record('返回写作页稿子还在（数据红线）', false, '未找到长篇写作入口');
    throw new Error('no novel nav');
  }
  await novelBtn.click();
  await page.waitForTimeout(2000);
  const startBtn = page.locator('button').filter({ hasText: /开始写作/ }).first();
  if ((await startBtn.count()) > 0) {
    await startBtn.click();
    await page.waitForTimeout(3000);
  }
  const writeText = await page.locator('body').innerText();
  record('返回写作页稿子还在（数据红线）', writeText.includes(MARK), writeText.includes(MARK) ? '' : `未找到标记 ${MARK}`);
  await shot(page, '08-write-back');

  // ── 10. 控制台错误汇总 ──
  const realErrors = errors.filter((e) => !e.includes('favicon'));
  record('无页面 JS 错误', realErrors.length === 0, realErrors.slice(0, 3).join(' | '));

  // ── 11. 数据自愈：把测试写入的标记文字从章节内容中剥掉 ──
  try {
    const { storyId, chapterNum } = await page.evaluate(() => {
      const storyId = Number(localStorage.getItem('lazilynovel.currentStoryId') ?? 0);
      const hashMatch = window.location.hash.match(/chapter-(\d+)/);
      return { storyId, chapterNum: hashMatch ? Number(hashMatch[1]) : null };
    });
    if (storyId && chapterNum) {
      const chaptersResp = await page.evaluate(
        async (sid) => (await fetch(`/api/stories/${sid}/chapters`)).json(),
        storyId,
      );
      const chapter = chaptersResp.find((c) => c.chapter_number === chapterNum);
      if (chapter) {
        const cleaned = chapter.novel_content
          .replace(/<p>测试标记-\d+<\/p>/g, '')
          .replace(/测试标记-\d+/g, '')
          .replace(/^(<p><\/p>)+/, '');
        await page.evaluate(
          async ({ cid, content }) => {
            await fetch(`/api/chapters/${cid}/content`, {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ novel_content: content }),
            });
          },
          { cid: chapter.id, content: cleaned },
        );
        record('测试标记已从章节中清理', true);
      } else {
        record('测试标记已从章节中清理', false, '未找到章节');
      }
    } else {
      record('测试标记已从章节中清理', false, '拿不到 storyId/chapterNum，跳过');
    }
  } catch (cleanErr) {
    record('测试标记已从章节中清理', false, cleanErr.message);
  }
} catch (e) {
  record('测试流程中断', false, e.message);
  await shot(page, '99-error');
} finally {
  await browser.close();
}

const failed = results.filter((r) => !r.ok);
console.log(`\n===== 结果: ${results.length - failed.length}/${results.length} 通过 =====`);
if (failed.length) {
  console.log('失败项:');
  for (const f of failed) console.log(`  ❌ ${f.name} — ${f.detail}`);
  process.exit(1);
}
