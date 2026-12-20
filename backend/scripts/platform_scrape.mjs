#!/usr/bin/env node
// 番茄 / 起点公开榜单与书籍预览适配器。
// 输出结构与七猫脚本保持一致，服务层只按 platform 分派。
import { randomUUID } from "crypto";
import { readFileSync } from "fs";
import { dirname, join } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36";
const MOBILE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";
const FETCH_TIMEOUT_MS = 45_000;
const FANQIE_FONT = JSON.parse(readFileSync(join(__dirname, "fanqie_font_dict.json"), "utf-8"));

const FANQIE_CATEGORIES = {
  boy: [
    ["都市高武", "1014"], ["玄幻脑洞", "257"], ["男频衍生", "1016"], ["西方奇幻", "1141"],
    ["东方仙侠", "1140"], ["科幻末世", "8"], ["都市日常", "261"], ["都市修真", "124"],
    ["历史古代", "273"], ["战神赘婿", "27"], ["都市种田", "263"], ["传统玄幻", "258"],
    ["历史脑洞", "272"], ["悬疑脑洞", "539"], ["都市脑洞", "262"], ["悬疑灵异", "751"],
    ["抗战谍战", "504"], ["游戏体育", "746"], ["动漫衍生", "718"],
  ],
  girl: [
    ["古风世情", "1139"], ["科幻末世", "8"], ["游戏体育", "746"], ["女频衍生", "1015"],
    ["玄幻言情", "248"], ["种田", "23"], ["年代", "79"], ["现言脑洞", "267"],
    ["宫斗宅斗", "246"], ["悬疑脑洞", "539"], ["古言脑洞", "253"], ["快穿", "24"],
    ["青春甜宠", "749"], ["星光璀璨", "745"], ["女频悬疑", "747"], ["职场婚恋", "750"],
    ["豪门总裁", "748"], ["民国言情", "1017"],
  ],
};

const QIDIAN_RANK_TYPES = {
  new: { endpoint: "newbooklist", title: "新书榜" },
  hot_date: { endpoint: "hotsaleslist", title: "畅销榜" },
  hot_month: { endpoint: "yuepiaolist", title: "月票榜" },
};

const QIDIAN_CATEGORIES = {
  boy: [
    ["玄幻", "21"], ["都市", "4"], ["仙侠", "22"], ["科幻", "9"], ["轻小说", "12"],
    ["历史", "5"], ["奇幻", "1"], ["游戏", "7"], ["武侠", "2"], ["诸天无限", "20109"],
    ["悬疑灵异", "10"], ["短篇", "20076"], ["军事", "6"], ["现实", "15"], ["体育", "8"],
  ],
  girl: [
    ["玄幻言情", "84"], ["仙侠奇缘", "81"], ["古代言情", "80"], ["科幻空间", "86"],
    ["现代言情", "82"], ["游戏竞技", "88"], ["悬疑灵异", "10"], ["悬疑推理", "85"],
    ["轻小说", "12"],
  ],
};

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function parseArgs(argv) {
  const opts = {
    platform: "",
    sex: "boy",
    type: "new",
    time: "date",
    top: 20,
    chapters: 3,
    category: "",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (!arg.startsWith("--")) continue;
    const eq = arg.indexOf("=");
    const key = eq >= 0 ? arg.slice(0, eq) : arg;
    const value = eq >= 0 ? arg.slice(eq + 1) : argv[++i];
    if (key === "--platform") opts.platform = value;
    else if (key === "--sex") opts.sex = value;
    else if (key === "--type") opts.type = value;
    else if (key === "--time") opts.time = value;
    else if (key === "--top") opts.top = Number(value);
    else if (key === "--chapters") opts.chapters = Number(value);
    else if (key === "--category") opts.category = value;
  }
  return opts;
}

async function fetchText(url, { headers = {}, platform = "" } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      redirect: "follow",
      signal: controller.signal,
      headers: {
        "User-Agent": platform === "qidian" ? MOBILE_UA : UA,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        Accept: "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        Referer: platform === "qidian" ? "https://m.qidian.com/" : "https://fanqienovel.com/",
        ...headers,
      },
    });
    if (!res.ok) throw new Error(`目标站返回 HTTP ${res.status}`);
    return await res.text();
  } catch (error) {
    if (error?.name === "AbortError") throw new Error(`请求超时（${FETCH_TIMEOUT_MS / 1000} 秒）`);
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

async function fetchJson(url, options) {
  const text = await fetchText(url, options);
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("目标站返回的不是合法 JSON");
  }
}

function decodeFanqie(text) {
  return Array.from(String(text ?? ""))
    .map((char) => FANQIE_FONT[String(char.codePointAt(0))] ?? char)
    .join("");
}

function countPrivateUse(text) {
  let count = 0;
  for (const char of String(text ?? "")) {
    const cp = char.codePointAt(0) || 0;
    if ((cp >= 0xe000 && cp <= 0xf8ff) || cp >= 0xf0000) count += 1;
  }
  return count;
}

function decodeHtmlEntities(text) {
  return String(text ?? "")
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => String.fromCodePoint(Number.parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, num) => String.fromCodePoint(Number(num)));
}

function normalizeText(text) {
  return decodeFanqie(
    decodeHtmlEntities(
      String(text ?? "")
        .replace(/<br\s*\/?>/gi, "\n")
        .replace(/<\/(?:p|div|section)>/gi, "\n")
        .replace(/<[^>]+>/g, ""),
    ),
  )
    .replace(/\r\n?/g, "\n")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function formatCount(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n >= 100_000_000) return `${(n / 100_000_000).toFixed(n >= 1_000_000_000 ? 0 : 1)}亿`;
  if (n >= 10_000) return `${(n / 10_000).toFixed(n >= 100_000 ? 0 : 1)}万`;
  return String(Math.round(n));
}

function formatWords(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return "—";
  return `${(n / 10_000).toFixed(n >= 1_000_000 ? 0 : 1)}万字`;
}

function extractAssignedJson(html, marker) {
  const input = String(html ?? "");
  const index = input.indexOf(marker);
  if (index < 0) return null;
  let start = index + marker.length;
  while (start < input.length && input[start] !== "{") start += 1;
  if (start >= input.length) return null;

  const stack = [];
  let inString = false;
  let escaped = false;
  for (let i = start; i < input.length; i += 1) {
    const char = input[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === "\\") escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === "{" || char === "[") stack.push(char);
    else if (char === "}" || char === "]") {
      const last = stack.pop();
      if (!last || (char === "}" && last !== "{") || (char === "]" && last !== "[")) return null;
      if (stack.length === 0) {
        try {
          return JSON.parse(input.slice(start, i + 1));
        } catch {
          return null;
        }
      }
    }
  }
  return null;
}

function extractPageContext(html) {
  const match = String(html ?? "").match(
    /<script id="vite-plugin-ssr_pageContext" type="application\/json">([\s\S]*?)<\/script>/,
  );
  if (!match) throw new Error("起点页面数据不存在，可能触发了站点验证");
  try {
    return JSON.parse(match[1]).pageContext;
  } catch {
    throw new Error("起点页面数据解析失败");
  }
}

// ─── 番茄 ─────────────────────────────────────────────

async function fetchFanqieCategory(categoryName, categoryId, sex, mold, limit) {
  const gender = sex === "girl" ? 0 : 1;
  const url = new URL("https://fanqienovel.com/api/rank/category/list");
  url.search = new URLSearchParams({
    app_id: "2503",
    rank_list_type: "3",
    offset: "0",
    limit: String(limit),
    category_id: categoryId,
    rank_version: "",
    gender: String(gender),
    rankMold: String(mold),
  }).toString();
  const payload = await fetchJson(url, {
    platform: "fanqie",
    headers: { Referer: `https://fanqienovel.com/rank/${gender}_${mold}_${categoryId}` },
  });
  if (payload?.code !== 0) throw new Error(payload?.message || "番茄榜单接口失败");
  const books = payload?.data?.book_list;
  if (!Array.isArray(books)) return [];
  return books.map((book, index) => ({
    ...book,
    _categoryName: categoryName,
    _categoryPos: Number(book.currentPos) || index + 1,
  }));
}

async function fetchFanqieRank(opts) {
  const mold = opts.type === "new" ? 1 : 2;
  const categories = FANQIE_CATEGORIES[opts.sex] || FANQIE_CATEGORIES.boy;
  const selected = categories.find(([, id]) => id === opts.category) || categories[0];
  const [categoryName, categoryId] = selected;
  const sorted = (await fetchFanqieCategory(
    categoryName,
    categoryId,
    opts.sex,
    mold,
    opts.top,
  ))
    .sort((a, b) => a._categoryPos - b._categoryPos)
    .slice(0, opts.top);
  if (sorted.length === 0) throw new Error("番茄分类榜单为空");

  const decodedTitles = sorted.map((book) => decodeFanqie(book.bookName));
  const garbled = decodedTitles.filter((title) => countPrivateUse(title) >= 2).length;
  if (sorted.length >= 3 && garbled / sorted.length > 0.5) {
    throw new Error("番茄字体解码失败（站点更换了混淆字体）");
  }

  const books = sorted.map((book, index) => {
    const readCount = Number(book.read_count || book.readCount || 0);
    return {
      rank: index + 1,
      title: decodeFanqie(book.bookName),
      author: decodeFanqie(book.author),
      category: book._categoryName,
      category1: book._categoryName,
      words: formatWords(book.wordNumber),
      heat: formatCount(readCount),
      status: String(book.creationStatus) === "1" ? "连载" : "完结",
      latest_chapter: decodeFanqie(book.lastChapterTitle),
      book_id: String(book.bookId),
      intro: normalizeText(book.abstract),
      cover: String(book.thumbUri || ""),
      metric_label: "在读",
    };
  });

  const sexLabel = opts.sex === "girl" ? "女生" : "男生";
  const typeLabel = opts.type === "new" ? "新书榜" : "阅读榜";
  return {
    platform: "fanqie",
    label: `${sexLabel}${typeLabel} · ${categoryName}`,
    date: today(),
    books,
    categories: categories.map(([name, id]) => ({ id, name })),
    active_category: categoryId,
    supports_all: false,
  };
}

async function fetchFanqieBook(bookId, chapters) {
  const html = await fetchText(`https://fanqienovel.com/page/${bookId}`, { platform: "fanqie" });
  const state = extractAssignedJson(html, "window.__INITIAL_STATE__");
  const page = state?.page;
  if (!page?.bookName) throw new Error("番茄书籍详情解析失败");

  const chapterItems = (page.chapterListWithVolume || []).flatMap((volume) =>
    Array.isArray(volume) ? volume : (volume?.chapterList || []),
  );
  const wanted = chapterItems.slice(0, Math.max(3, Math.min(chapters, chapterItems.length)));
  const resultChapters = [];
  for (const chapter of wanted) {
    const chapterHtml = await fetchText(`https://fanqienovel.com/reader/${chapter.itemId}`, { platform: "fanqie" });
    const chapterState = extractAssignedJson(chapterHtml, "window.__INITIAL_STATE__");
    const data = chapterState?.reader?.chapterData;
    const text = normalizeText(data?.content);
    if (!text) continue;
    resultChapters.push({
      n: resultChapters.length + 1,
      title: decodeFanqie(data?.title || chapter.title || `第${resultChapters.length + 1}章`),
      text,
    });
  }

  return {
    platform: "fanqie",
    title: decodeFanqie(page.bookName),
    author: decodeFanqie(page.author || page.authorName),
    book_id: String(bookId),
    intro: normalizeText(page.abstract || page.description),
    cover: String(page.thumbUri || page.thumbUrl || ""),
    date: today(),
    chapters: resultChapters,
  };
}

// ─── 起点 ─────────────────────────────────────────────

let qidianCookie = "";

async function ensureQidianCookie(force = false) {
  if (!force && /_csrfToken=/.test(qidianCookie)) return qidianCookie;
  let csrf = "";
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
    const res = await fetch("https://m.qidian.com/rank/hotsales/", {
      redirect: "follow",
      signal: controller.signal,
      headers: {
        "User-Agent": MOBILE_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        Accept: "text/html,application/xhtml+xml",
      },
    });
    clearTimeout(timer);
    const setCookies = typeof res.headers.getSetCookie === "function"
      ? res.headers.getSetCookie()
      : [res.headers.get("set-cookie") || ""];
    for (const line of setCookies) {
      const match = String(line).match(/(?:^|[,\s])_csrfToken=([^;,\s]+)/);
      if (match) csrf = match[1];
    }
  } catch {
    // 接口只要求客户端携带一个稳定的 CSRF cookie；页面预取失败时本地生成。
  }
  qidianCookie = `_csrfToken=${csrf || randomUUID()}`;
  return qidianCookie;
}

async function fetchQidianRankPage(endpoint, gender, pageNum, forceCookie = false, catId = "") {
  const cookie = await ensureQidianCookie(forceCookie);
  const csrf = cookie.slice(cookie.indexOf("=") + 1);
  const url = new URL(`https://m.qidian.com/webcommon/rank/${endpoint}`);
  const params = {
    gender,
    pageNum: String(pageNum),
    _csrfToken: csrf,
  };
  if (catId) params.catId = catId;
  url.search = new URLSearchParams(params).toString();
  const payload = await fetchJson(url, {
    platform: "qidian",
    headers: {
      Cookie: cookie,
      Referer: "https://m.qidian.com/rank/hotsales/",
    },
  });
  if (payload?.code === 1403 && !forceCookie) {
    return fetchQidianRankPage(endpoint, gender, pageNum, true, catId);
  }
  if (payload?.code !== 0) throw new Error(payload?.msg || "起点榜单接口失败");
  return payload?.data || {};
}

async function fetchQidianRank(opts) {
  const key = opts.type === "new" ? "new" : `hot_${opts.time}`;
  const rankType = QIDIAN_RANK_TYPES[key] || QIDIAN_RANK_TYPES.hot_date;
  const gender = opts.sex === "girl" ? "female" : "male";
  const categories = QIDIAN_CATEGORIES[opts.sex] || QIDIAN_CATEGORIES.boy;
  const selected = categories.find(([, id]) => id === opts.category) || null;
  const books = [];
  const seen = new Set();
  for (let pageNum = 1; pageNum <= 5 && books.length < opts.top; pageNum += 1) {
    const data = await fetchQidianRankPage(
      rankType.endpoint,
      gender,
      pageNum,
      Boolean(selected),
      selected?.[1],
    );
    const records = Array.isArray(data.records) ? data.records : [];
    for (const record of records) {
      const id = String(record.bid || "");
      if (!id || seen.has(id)) continue;
      seen.add(id);
      books.push({
        rank: books.length + 1,
        title: String(record.bName || ""),
        author: String(record.bAuth || ""),
        category: [record.cat, record.subCat].filter(Boolean).join("/"),
        category1: String(record.cat || ""),
        words: String(record.cnt || ""),
        heat: String(record.rankCnt || "—"),
        status: "—",
        latest_chapter: "",
        book_id: id,
        intro: normalizeText(record.desc),
        cover: `https://bookcover.yuewen.com/qdbimg/349573/${id}/180`,
        metric_label: rankType.endpoint === "yuepiaolist" ? "月票" : "—",
      });
      if (books.length >= opts.top) break;
    }
    if (data.isLast === 1 || records.length === 0) break;
  }
  if (books.length === 0) throw new Error("起点榜单为空，可能触发了站点验证");

  const sexLabel = opts.sex === "girl" ? "女生" : "男生";
  return {
    platform: "qidian",
    label: `${sexLabel}${rankType.title}${selected ? ` · ${selected[0]}` : ""}`,
    date: today(),
    books,
    categories: categories.map(([name, id]) => ({ id, name })),
    active_category: selected?.[1] || "",
    supports_all: true,
  };
}

async function fetchQidianBook(bookId, chapters) {
  const detailHtml = await fetchText(`https://m.qidian.com/book/${bookId}/`, { platform: "qidian" });
  const detail = extractPageContext(detailHtml)?.pageProps?.pageData;
  const info = detail?.bookInfo;
  if (!info?.bookName) throw new Error("起点书籍详情解析失败");

  const catalogHtml = await fetchText(`https://m.qidian.com/book/${bookId}/catalog/`, { platform: "qidian" });
  const catalog = extractPageContext(catalogHtml)?.pageProps?.pageData;
  const chapterItems = (catalog?.vs || []).flatMap((volume) => volume?.cs || []);
  const wanted = chapterItems.slice(0, Math.max(3, Math.min(chapters, chapterItems.length)));
  const resultChapters = [];
  for (const chapter of wanted) {
    const chapterHtml = await fetchText(
      `https://m.qidian.com/chapter/${bookId}/${chapter.id}/`,
      { platform: "qidian" },
    );
    const chapterInfo = extractPageContext(chapterHtml)?.pageProps?.pageData?.chapterInfo;
    const text = normalizeText(chapterInfo?.content);
    if (!text) continue;
    resultChapters.push({
      n: resultChapters.length + 1,
      title: String(chapterInfo?.chapterName || chapter.cN || `第${resultChapters.length + 1}章`),
      text,
    });
  }

  return {
    platform: "qidian",
    title: String(info.bookName),
    author: String(info.authorName || ""),
    book_id: String(bookId),
    intro: normalizeText(info.desc),
    cover: `https://bookcover.yuewen.com/qdbimg/349573/${bookId}/600`,
    date: today(),
    chapters: resultChapters,
  };
}

async function main() {
  const command = process.argv[2];
  const opts = parseArgs(process.argv.slice(3));
  let result;
  if (command === "rank") {
    if (opts.platform === "fanqie") result = await fetchFanqieRank(opts);
    else if (opts.platform === "qidian") result = await fetchQidianRank(opts);
    else throw new Error(`不支持的平台：${opts.platform || "（空）"}`);
  } else if (command === "book") {
    const bookId = process.argv.slice(3).find((arg) => !arg.startsWith("--") && /^\d+$/.test(arg));
    if (!bookId) throw new Error("缺少 bookId");
    if (opts.platform === "fanqie") result = await fetchFanqieBook(bookId, opts.chapters);
    else if (opts.platform === "qidian") result = await fetchQidianBook(bookId, opts.chapters);
    else throw new Error(`不支持的平台：${opts.platform || "（空）"}`);
  } else {
    throw new Error("用法: platform_scrape.mjs rank|book --platform=fanqie|qidian [...]");
  }
  process.stdout.write(JSON.stringify(result));
}

main().catch((error) => {
  process.stderr.write(error?.message || String(error));
  process.exit(1);
});
