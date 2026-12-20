#!/usr/bin/env node
// 七猫小说抓取脚本（纯 HTTP + 无头浏览器后备）
// 源自 qimao-novel-scraper skill，产品化适配：--json 结构化输出。
// 2026-08：七猫加装了阿里云 WAF（acw_sc__v2 JS challenge），纯 HTTP 首次请求会
// 被拦截；fallback 链：curl → 带已解 cookie 的 curl → 无头浏览器（解出 cookie 并持久化）。
// 用法：
//   node qimao_scrape.mjs rank [--sex boy|girl] [--type new|hot] [--time date|month] [--top N] [--json]
//   node qimao_scrape.mjs book <bookid> [--chapters N] [--json]
import { execSync } from "child_process";
import { readFileSync } from "fs";
import { dirname, join } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36";
const COOKIE_FILE = join(__dirname, ".qimao_cookies.json");

// 判断页面是否为 WAF challenge（真实页必含 __NUXT__ 或正文容器）
function isChallenge(html) {
  return !/__NUXT__|chapter-detail-article/.test(html);
}

function curlGet(url, cookie) {
  const ck = cookie ? `-b "${cookie}"` : "";
  return execSync(`curl -sL --compressed -A "${UA}" ${ck} "${url}"`, { maxBuffer: 50 * 1024 * 1024 }).toString("utf-8");
}

function loadCookie() {
  try {
    const data = JSON.parse(readFileSync(COOKIE_FILE, "utf-8"));
    if (Date.now() - data.savedAt > 50 * 60 * 1000) return null;
    const acw = (data.cookies || []).find((c) => c.name === "acw_sc__v2");
    return acw ? `acw_sc__v2=${acw.value}` : null;
  } catch {
    return null;
  }
}

function browserGet(url) {
  return execSync(
    `node "${join(__dirname, "fetch_via_browser.mjs")}" --save-cookies "${COOKIE_FILE}" "${url}" 30`,
    { maxBuffer: 50 * 1024 * 1024 },
  ).toString("utf-8");
}

function get(url) {
  // 1) 直连
  try {
    const html = curlGet(url);
    if (!isChallenge(html)) return html;
  } catch { /* 继续 */ }
  // 2) 已解 cookie
  const cookie = loadCookie();
  if (cookie) {
    try {
      const html = curlGet(url, cookie);
      if (!isChallenge(html)) return html;
    } catch { /* 继续 */ }
  }
  // 3) 无头浏览器解 challenge（cookie 已持久化，后续请求走快路径）
  return browserGet(url);
}

// 从 SSR 页面提取 window.__NUXT__ 并 eval 成干净对象
function extractNuxT(html) {
  const m = html.match(/window\.__NUXT__\s*=\s*(.*?)<\/script>/s);
  if (!m) throw new Error("__NUXT__ not found");
  return eval(m[1]);
}

// 递归查找对象里的某个 key
function deepFind(obj, key) {
  if (obj && typeof obj === "object") {
    if (obj[key] !== undefined) return obj[key];
    for (const k in obj) { const r = deepFind(obj[k], key); if (r !== undefined) return r; }
  }
  return undefined;
}

// 在对象树里找 chapterInfo + nextChapter 结构（章节页导航数据）
function findChapterNav(obj) {
  if (obj && typeof obj === "object") {
    if (obj.chapterInfo && obj.nextChapter) return obj;
    for (const k in obj) { const r = findChapterNav(obj[k]); if (r) return r; }
  }
  return null;
}

// 从 HTML 片段提取 <p> 段落文本
function extractParagraphs(html) {
  return [...html.matchAll(/<p[^>]*>([\s\S]*?)<\/p>/g)]
    .map(x => x[1].replace(/<[^>]+>/g, "").trim())
    .filter(Boolean).join("\n");
}

// 从章节页提取正文（.chapter-detail-article 容器内的 <p> 段落）
function extractContent(html) {
  const i = html.indexOf("chapter-detail-article");
  if (i < 0) return extractParagraphs(html);
  const seg = html.slice(i, i + 12000);
  return extractParagraphs(seg);
}

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function parseArgs(argv) {
  const opts = { sex: "boy", type: "new", time: "date", top: 20, chapters: 3, json: false };
  // 支持 `--key value` 与 `--key=value` 两种形式；位置参数（bookId）与未知参数跳过不消费
  const VALUE_KEYS = new Set(["--sex", "--type", "--time", "--top", "--chapters"]);
  const kv = (a) => {
    const i = a.indexOf("=");
    return i >= 0 ? [a.slice(0, i), a.slice(i + 1)] : [a, null];
  };
  for (let i = 0; i < argv.length; i++) {
    const [key, inline] = kv(argv[i]);
    if (key === "--json") { opts.json = true; continue; }
    if (!VALUE_KEYS.has(key)) continue;
    const value = inline !== null ? inline : argv[++i];
    if (key === "--sex") opts.sex = value;
    else if (key === "--type") opts.type = value;
    else if (key === "--time") opts.time = value;
    else if (key === "--top") opts.top = parseInt(value, 10);
    else if (key === "--chapters") opts.chapters = parseInt(value, 10);
  }
  return opts;
}

// ---------- 子命令: rank 扫榜 ----------
async function cmdRank(argv) {
  const o = parseArgs(argv);
  const label = `${o.sex === "girl" ? "女生" : "男生"}${o.type === "new" ? "新书" : "热销"}榜·${o.time === "date" ? "日榜" : "月榜"}`;
  const mapBook = (b, i) => ({
    rank: i + 1,
    title: b.title,
    author: b.author,
    category: `${b.category1_name || ""}/${b.category2_name || ""}`,
    category1: b.category1_name || "",
    words: b.words_num || "",
    heat: `${b.number || ""}${b.unit || ""}`,
    status: b.is_over === true || String(b.is_over) === "1" ? "完结" : "连载",
    latest_chapter: b.latest_chapter_title || "",
    book_id: String(b.book_id || ""),
    intro: (b.intro || "").trim(),
    cover: b.image_link || "",
  });

  let list = [];
  try {
    const rankType = o.type === "new" ? 2 : 1;
    const dateType = o.time === "date" ? 1 : 2;
    const pageCount = Math.max(1, Math.ceil(o.top / 20));
    for (let page = 1; page <= pageCount; page += 1) {
      const apiUrl = `https://www.qimao.com/qimaoapi/api/rank/book-list?is_girl=${o.sex === "girl" ? 1 : 0}&rank_type=${rankType}&date_type=${dateType}&date=&page=${page}`;
      const payload = JSON.parse(curlGet(apiUrl));
      const rows = payload?.data?.table_data;
      if (!Array.isArray(rows) || rows.length === 0) break;
      list.push(...rows);
      if (rows.length < 20 || list.length >= o.top) break;
    }
  } catch {
    // 官方 JSON 接口异常时退回 SSR 页面内嵌数据（通常只有前 20 名）。
    list = [];
  }

  if (list.length === 0) {
    const url = `https://www.qimao.com/paihang/${o.sex}/${o.type}/${o.time}`;
    const nuxT = extractNuxT(get(url));
    const fallback = deepFind(nuxT, "listData");
    if (!Array.isArray(fallback)) throw new Error("listData not found");
    list = fallback;
  }

  const books = list.slice(0, o.top).map(mapBook);

  if (o.json) {
    console.log(JSON.stringify({ label, date: today(), books }));
    return;
  }
  console.log(`# 七猫${label} TOP${Math.min(o.top, list.length)}（${today()}）`);
  books.forEach((b) => {
    console.log(`\n**${b.rank}. 《${b.title}》**（book_id=${b.book_id}）\n\n${b.intro || "（无简介）"}`);
  });
}

// ---------- 子命令: book 抓简介 + 前N章 ----------
async function cmdBook(argv) {
  const bookId = argv[0];
  const o = parseArgs(argv);
  if (!bookId) throw new Error("缺少 bookid");
  const want = Math.min(Math.max(o.chapters || 3, 3), 10);

  const detailHtml = get(`https://www.qimao.com/shuku/${bookId}/`);
  const detail = extractNuxT(detailHtml);
  const introData = deepFind(detail, "bookIntroData") || {};

  // 书名/作者从页面 <title> 提取（可靠，不受推荐书干扰）
  const titleTag = (detailHtml.match(/<title>(.*?)<\/title>/s) || [])[1] || "";
  const title = titleTag.split("免费阅读")[0] || "未知书名";
  const authorM = titleTag.match(/作者-(.*?)作品/);
  const author = authorM ? authorM[1] : (deepFind(detail, "author") || "");
  const intro = introData.intro || "";
  // 封面：详情页 readerCover 链接含 book_id（推荐位封面会干扰，故按 id 锁定）
  const coverM = detailHtml.match(new RegExp(`https://cdn\\.qimao\\.com/[^"'\\\\ ]*readerCover/[^"'\\\\ ]*${bookId}_\\d+x\\d+\\.(?:jpg|jpeg|png|webp)`));
  const cover = coverM ? coverM[0].split("?")[0] : "";

  const chapters = [];
  // 第1章：详情页内嵌
  chapters.push({
    n: 1,
    title: introData.first_chapter_title || "第1章",
    text: extractParagraphs(introData.first_chapter_content || ""),
  });
  // 第 2..N 章：阅读器页拿第 2 章 id，沿 nextChapter 递推
  let nav = findChapterNav(extractNuxT(get(`https://www.qimao.com/reader/index/${bookId}/`)));
  while (chapters.length < want && nav?.nextChapter?.chapter_id) {
    const html = get(`https://www.qimao.com/shuku/${bookId}-${nav.nextChapter.chapter_id}/`);
    nav = findChapterNav(extractNuxT(html));
    if (!nav?.chapterInfo) break;
    chapters.push({
      n: chapters.length + 1,
      title: nav.chapterInfo.title || `第${chapters.length + 1}章`,
      text: extractContent(html),
    });
  }

  if (o.json) {
    console.log(JSON.stringify({ title, author, book_id: bookId, intro, cover, date: today(), chapters }));
    return;
  }
  console.log(`# 《${title}》 前${want}章原文\n\n- 作者：${author}\n- book_id：${bookId}\n- 抓取日期：${today()}\n\n## 简介\n\n${intro.trim() || "（无）"}`);
  for (const c of chapters) {
    console.log(`\n## 第${c.n}章 ${c.title.replace(/^第\d+章\s*/, "")}\n\n${c.text || "（正文抓取失败）"}`);
  }
}

// ---------- 入口 ----------
const cmd = process.argv[2];
const rest = process.argv.slice(3);
try {
  if (cmd === "rank") await cmdRank(rest);
  else if (cmd === "book") await cmdBook(rest);
  else {
    console.error("用法: node qimao_scrape.mjs rank|book [...]");
    process.exit(1);
  }
} catch (e) {
  console.error("抓取失败:", e.message);
  process.exit(1);
}
