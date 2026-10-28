#!/usr/bin/env node
// 七猫抓取的浏览器后备方案：阿里云 WAF JS challenge 无法用纯 HTTP 通过时，
// 用无头 Chromium 执行 challenge（自动拿 cookie + reload），返回最终 HTML。
//
// 用法：node fetch_via_browser.mjs [--save-cookies 文件] <url> [超时秒]
// 输出：stdout 打印最终页面 HTML（仅真实页面，challenge 已通过）
// cookie 持久化：解决 challenge 后把 cookie 存文件，后续 curl 可复用（有效期约 1 小时）。
import { createRequire } from "module";
import { fileURLToPath } from "url";
import { dirname, resolve } from "path";
import { existsSync, readFileSync, writeFileSync } from "fs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const frontendNodeModules = resolve(__dirname, "../../frontend/node_modules");
// 容器有独立的抓取依赖；本地开发兼容现有前端安装，无需再装一份浏览器库。
const backendRequire = createRequire(import.meta.url);
let chromium;
try {
  ({ chromium } = backendRequire("playwright-core"));
} catch (error) {
  if (error.code !== "MODULE_NOT_FOUND") throw error;
  ({ chromium } = createRequire(resolve(frontendNodeModules, "noop.js"))("playwright-core"));
}

const UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36";
const COOKIE_MAX_AGE_MS = 50 * 60 * 1000; // 50 分钟内复用，略小于服务端 1 小时有效期

let saveCookies = null;
const args = process.argv.slice(2);
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--save-cookies") saveCookies = args[++i];
}
const url = args.find((a) => a.startsWith("http"));
const timeoutMs = (Number(args[args.length - 1]) || 30) * 1000;
if (!url) {
  console.error("缺少 URL");
  process.exit(1);
}

function loadSavedCookies() {
  if (!saveCookies || !existsSync(saveCookies)) return null;
  try {
    const data = JSON.parse(readFileSync(saveCookies, "utf-8"));
    if (Date.now() - data.savedAt > COOKIE_MAX_AGE_MS) return null;
    return data.cookies;
  } catch {
    return null;
  }
}

// playwright-core 不自带浏览器：优先用 playwright 管理的 Chromium，
// 本机没有时退回系统 Chrome（channel: "chrome"），避免强制下载浏览器。
let browser;
try {
  browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined });
} catch {
  browser = await chromium.launch({ headless: true, channel: "chrome" });
}
try {
  const context = await browser.newContext({ userAgent: UA });
  // 有可用 cookie 时直接注入，跳过 challenge（快路径）
  const saved = loadSavedCookies();
  if (saved) await context.addCookies(saved);

  const page = await context.newPage();
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: timeoutMs });
  // 等 challenge 自动执行并 reload 出真实内容：
  // 真实页有 window.__NUXT__（SSR 数据）或正文容器；challenge 页只有 #renderData
  await page.waitForFunction(
    () => window.__NUXT__ !== undefined || document.querySelector(".chapter-detail-article") !== null,
    undefined, { timeout: timeoutMs },
  ).catch(() => {});
  await page.waitForTimeout(1500);

  const html = await page.content();
  process.stdout.write(html);

  if (saveCookies) {
    const cookies = await context.cookies();
    writeFileSync(saveCookies, JSON.stringify({ savedAt: Date.now(), cookies }), "utf-8");
  }
} finally {
  await browser.close();
}
