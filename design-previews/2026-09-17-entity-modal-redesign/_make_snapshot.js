const puppeteer = require('puppeteer-core');
const fs = require('fs');

const TABS = ['档案', '关系', '时间线', '物品'];
const OUT = '/Users/lazily/Desktop/懒人写作/LazilyNovel/design-previews/2026-09-17-entity-modal-redesign/real-snapshot.html';

const openPerson = async (p) => {
  await p.goto('http://127.0.0.1:5173/world/96', { waitUntil: 'networkidle2' });
  await new Promise(r => setTimeout(r, 2600));
  await p.evaluate(() => {
    const btn = [...document.querySelectorAll('button, a')].find(e => (e.textContent || '').trim() === '百科');
    if (btn) btn.click();
  });
  await new Promise(r => setTimeout(r, 2800));
  await p.evaluate(() => {
    const all = [...document.querySelectorAll('button, [role="button"], li, article, a')];
    const t = all
      .filter((e) => (e.textContent || '').trim().startsWith('许三观') && (e.textContent || '').includes('主要人物'))
      .sort((a, b) => a.textContent.length - b.textContent.length)[0];
    if (t) t.click();
  });
  await new Promise(r => setTimeout(r, 2400));
};

// 抓当前弹窗：样式表 + dialog HTML；关系图的 canvas 转成 <img> 一起带走
const capture = () => {
  const dlg = document.querySelector('[role="dialog"]');
  if (!dlg) return null;
  const clone = dlg.cloneNode(true);
  const srcCanvas = dlg.querySelector('.pm-graph canvas');
  const dstCanvas = clone.querySelector('.pm-graph canvas');
  if (srcCanvas && dstCanvas) {
    const img = document.createElement('img');
    img.src = srcCanvas.toDataURL('image/png');
    img.setAttribute('style', 'display:block;border-radius:10px;width:100%');
    dstCanvas.replaceWith(img);
  }
  clone.removeAttribute('role');
  clone.removeAttribute('aria-modal');
  const styles = [...document.querySelectorAll('style')].map((s) => s.textContent).join('\n');
  return { html: clone.outerHTML, styles };
};

(async () => {
  const b = await puppeteer.launch({
    executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: 'new', args: ['--no-sandbox'],
  });
  const p = await b.newPage();
  await p.setViewport({ width: 1512, height: 1000, deviceScaleFactor: 2 });

  await openPerson(p);
  const person = {};
  for (const t of TABS) {
    await p.evaluate((name) => {
      const el = [...document.querySelectorAll('.pm-tab')].find(e => e.textContent.includes(name));
      if (el) el.click();
    }, t);
    await new Promise(r => setTimeout(r, t === '关系' ? 4200 : 900));
    person[t] = await p.evaluate(capture);
    console.log('抓取 tab:', t, person[t] ? person[t].html.length + ' 字节' : '失败');
  }
  const title = await p.evaluate(() => document.querySelector('.pm-title').textContent.trim());

  // 地点档案（人物 → 地点的桥）
  await openPerson(p);
  await p.evaluate(() => {
    const chip = document.querySelector('.pm-xp .loc');
    if (chip) chip.click();
  });
  await new Promise(r => setTimeout(r, 2400));
  const loc = await p.evaluate(capture);
  const locTitle = await p.evaluate(() => {
    const el = document.querySelector('.pm-title');
    return el ? el.textContent.trim() : '';
  });
  console.log('抓取地点档案:', locTitle, loc ? loc.html.length + ' 字节' : '失败');

  const styles = (person['档案'] || loc).styles;
  const tabsHtml = TABS.map((t, i) =>
    `<div class="snap" data-tab="${t}"${i === 0 ? '' : ' hidden'}>${person[t] ? person[t].html : '<p>抓取失败</p>'}</div>`
  ).join('\n');
  const locHtml = `<div class="snap" data-tab="__loc" hidden>${loc ? loc.html : ''}</div>`;

  const page = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>实体档案弹窗 · 改版后真实快照</title>
<style>
${styles}
</style>
<style>
/* ── 快照包装：把真实弹窗从 fixed 模态里解放出来，平铺展示 ── */
html, body { margin: 0; background: #ebe4d7; }
body { padding: 26px 20px 60px; font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif; }
.wrap { max-width: 1040px; margin: 0 auto; }
.head { margin-bottom: 18px; }
.eyebrow { font-size: 10.5px; letter-spacing: .3em; color: #b45309; font-weight: 700; display: flex; align-items: center; gap: 10px; }
.eyebrow::before { content: ''; width: 22px; height: 1px; background: currentColor; opacity: .7; }
h1 { font-family: 'Source Han Serif SC', 'Songti SC', serif; font-size: 24px; font-weight: 900; margin: 10px 0 6px; color: #23211d; }
.sub { font-size: 12.5px; line-height: 1.85; color: #a49d8c; }
.switch { display: flex; flex-wrap: wrap; gap: 6px; margin: 18px 0 14px; }
.switch button {
  border: 1px solid #e6dfcf; background: #fdfcf7; border-radius: 9px; padding: 7px 15px;
  font-size: 12.5px; font-weight: 600; color: #6b6557; cursor: pointer; font-family: inherit;
  transition: .16s cubic-bezier(.22,1,.36,1);
}
.switch button:hover { border-color: #d5ccb6; }
.switch button.on { background: #23211d; border-color: #23211d; color: #fdfcf7; }
.note { font-size: 12px; color: #6b6557; background: #fdfcf7; border: 1px solid #e6dfcf;
        border-left: 3px solid #b45309; border-radius: 8px; padding: 10px 13px; margin-bottom: 16px; line-height: 1.75; }
/* 弹窗本体：改成静态块，去掉 max-height，动画不重放 */
.pm-modal { position: static !important; max-height: none !important; animation: none !important; }
.snap { animation: none; }
[hidden] { display: none !important; }
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div class="eyebrow">世界观 · 实体档案弹窗</div>
    <h1>改版后 · 真实渲染快照</h1>
    <p class="sub">
      下面每一屏都是<b>从运行中的前端直接抓下来的真实 DOM</b>（样式表原样内联，关系图是 canvas 转的图片），
      数据取自《许三观卖血记》（novel 96）的真实档案。切换按钮看四个 tab 与地点档案。
    </p>
  </div>
  <div class="note">
    <b>这版改了什么：</b>头部元信息 → 数据条（29 出场 / 1 首现 / 18 关系 / 152 经历 / 46 物品）；
    新增常驻<b>关系条</b>（点一下切人）；首屏从「6 行外貌」换成「<b>最近经历</b>」（每条带可点的地点）；
    外貌降级折叠；「数据」tab 拆成「物品」；关系图换 <b>react-force-graph-2d</b>（点节点切人，
    位置交给力导向布局，<b>不做强制居中</b>）；高度改自适应（不再撑满 92vh 留出半屏空白）。
  </div>
  <div class="switch">
    ${TABS.map((t, i) => `<button data-go="${t}"${i === 0 ? ' class="on"' : ''}>${t}</button>`).join('\n    ')}
    <button data-go="__loc">地点档案（点经历里的地点 chip 进来）</button>
  </div>
  ${tabsHtml}
  ${locHtml}
</div>
<script>
  var btns = [].slice.call(document.querySelectorAll('.switch button'));
  var snaps = [].slice.call(document.querySelectorAll('.snap'));
  btns.forEach(function (b) {
    b.addEventListener('click', function () {
      btns.forEach(function (x) { x.classList.toggle('on', x === b); });
      snaps.forEach(function (s) { s.hidden = s.getAttribute('data-tab') !== b.getAttribute('data-go'); });
      window.scrollTo(0, 0);
    });
  });
</script>
</body>
</html>
`;

  fs.writeFileSync(OUT, page, 'utf8');
  console.log('已写出:', OUT, (page.length / 1024).toFixed(1) + ' KB');
  console.log('人物:', title, '| 地点:', locTitle);
  await b.close();
})();
