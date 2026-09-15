#!/usr/bin/env node
/**
 * 死模块检测：从入口出发做可达性分析，报出没人 import 的模块。
 *
 * 为什么需要它：tsc / eslint / vitest 三个门禁全都**发现不了死代码** ——
 * 死代码类型正确、lint 干净、测试还可能全绿（历史上 personProfileViewModel
 * 有 3 个通过的测试，测的就是不可达代码）。所以死代码只能靠可达性分析抓。
 *
 * 用法：
 *   node scripts/check-dead-code.mjs            # 检查，有死模块则 exit 1
 *   node scripts/check-dead-code.mjs --list     # 只列出，不失败
 *
 * 入口（roots）：
 *   - src/main.tsx            Vite 入口
 *   - src/**\/*.test.{ts,tsx}  vitest 自己收集测试文件
 *   - src/**\/*.d.ts          类型声明（不参与运行时图，跳过检查）
 *
 * 已知不追求 100% 精确：只做静态 import / export-from / 动态 import("字面量")。
 * 拼字符串的动态导入会被漏报为「不可达」——这种情况请显式加进 ALLOWLIST。
 */
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs"
import { dirname, join, relative, resolve, sep } from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..")
const SRC = join(ROOT, "src")
const ALIAS_PREFIX = "@/" // → src/analysis/
const ALIAS_ROOT = join(SRC, "analysis")

/**
 * 有意保留但暂时不可达的模块。每条都要写清原因 + 保留理由。
 * 不要当垃圾桶：这里一旦膨胀，这个检查就失去意义了。
 */
const ALLOWLIST = new Map([
  [
    "src/analysis/pages/OutlinePage.tsx",
    "作者主动保留（AnalysisWorkspace.tsx:60：『OutlinePage/StorylineView 已并入总概页/时间线页，保留文件供复用』）",
  ],
  [
    "src/components/homePage/genWizard/PrintingView.tsx",
    "接入中的新功能（同目录 PlanResultView/ProgressBlock 已可达），接通后请从本表移除",
  ],
  [
    "src/components/homePage/genWizard/text.ts",
    "同上，PrintingView 的文案与数据处理",
  ],
  [
    "src/analysis/components/shared/MyEditsPanel.tsx",
    "接入中的新功能：override「我的编辑」面板，对应 WorldHubPage 的『待接：编辑模式（override 沙盒）』。编辑模式接通后请从本表移除",
  ],
  [
    "src/analysis/components/person/PersonPickerModal.tsx",
    "待确认处置：2026-09-13 93106a9『世界观档案统一为居中弹窗』后失去入口。其两步式（弹列表→选人→进档案）疑似已被 PersonHubPage 的一步式取代；若确认废弃，请删除文件并从本表移除",
  ],
  [
    "src/analysis/components/visualization/NovelMapGL.tsx",
    "未接入的 WebGL 地图渲染器。原先是靠 MapPage 里一行**被注释掉的 import**（『WebGL renderer — hidden until stable』）在可达性图里挂着的；2026-09-15 MapPage 下线后暴露为死模块。启用或正式废弃时请从本表移除。",
  ],
  [
    "src/analysis/lib/mapRenderer/",
    "同上：NovelMapGL 专用的地形/光影渲染器组（Hillshade / Parchment / SDF / TerrainCompositor / mapStyles）。目录级豁免，与 NovelMapGL 同进同退。（spaceTheme.ts 在组内但另有真实引用，不受影响）",
  ],
])

/**
 * ALLOWLIST 支持两种键：
 *   - 精确相对路径：豁免单个文件
 *   - 以 "/" 结尾的目录前缀：豁免整组（避免同一主题刷屏多条）
 */
function isAllowed(rel) {
  if (ALLOWLIST.has(rel)) return true
  for (const key of ALLOWLIST.keys()) {
    if (key.endsWith("/") && rel.startsWith(key)) return true
  }
  return false
}

const EXTS = [".ts", ".tsx"]

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue
    const full = join(dir, name)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (EXTS.some((e) => name.endsWith(e))) out.push(full)
  }
  return out
}

/** 把 import 说明符解析成绝对文件路径；解析不到（第三方包等）返回 null。 */
function resolveSpec(spec, fromFile) {
  let base
  if (spec.startsWith("@/")) base = join(ALIAS_ROOT, spec.slice(ALIAS_PREFIX.length))
  else if (spec.startsWith(".")) base = resolve(dirname(fromFile), spec)
  else return null // 第三方 / node: 等

  for (const cand of [
    base,
    ...EXTS.map((e) => base + e),
    ...EXTS.map((e) => join(base, "index" + e)),
  ]) {
    if (existsSync(cand) && statSync(cand).isFile()) return cand
  }
  return null
}

const IMPORT_RE = /(?:^|[^\w.])(?:import|export)\s[^;'"`]*?from\s*['"]([^'"]+)['"]/g
const BARE_IMPORT_RE = /(?:^|[^\w.])import\s*['"]([^'"]+)['"]/g
const DYNAMIC_IMPORT_RE = /import\(\s*['"]([^'"]+)['"]\s*\)/g

/**
 * 剥离注释（保留字符串字面量，避免误伤）。
 *
 * 为什么必须剥：import 正则会连注释里的一起匹配。真实事故 —— MapPage.tsx 里
 * 一行被注释掉的 `// import { NovelMapGL } from "..."`（"WebGL renderer —
 * hidden until stable"），让 NovelMapGL 及其引用的 mapRenderer/ 六个文件
 * 在可达性图里"永远活着"，直到 MapPage 本身被删才暴露。检测器不剥注释，
 * 就会系统性地漏报这类死代码 —— 而漏报正是这个脚本唯一要防的事。
 */
function stripComments(src) {
  let out = ""
  let i = 0
  let state = null // null | "'" | '"' | "`" | "//" | "/*"
  while (i < src.length) {
    const c = src[i], d = src[i + 1]
    if (state === null) {
      if (c === "/" && d === "/") { state = "//"; i += 2; continue }
      if (c === "/" && d === "*") { state = "/*"; i += 2; continue }
      if (c === "'" || c === '"' || c === "`") { state = c; out += c; i++; continue }
      out += c; i++; continue
    }
    if (state === "//") {
      if (c === "\n") { state = null; out += c }
      i++; continue
    }
    if (state === "/*") {
      if (c === "*" && d === "/") { state = null; i += 2; continue }
      if (c === "\n") out += c // 保留换行，别把相邻两行粘成一行
      i++; continue
    }
    if (c === "\\") { out += c + (d ?? ""); i += 2; continue }
    if (c === state) state = null
    out += c; i++; continue
  }
  return out
}

function importsOf(file) {
  const src = stripComments(readFileSync(file, "utf8"))
  const out = new Set()
  for (const re of [IMPORT_RE, BARE_IMPORT_RE, DYNAMIC_IMPORT_RE]) {
    re.lastIndex = 0
    let m
    while ((m = re.exec(src))) out.add(m[1])
  }
  return out
}

const all = walk(SRC)
const isTest = (f) => /\.test\.(ts|tsx)$/.test(f)
const isDecl = (f) => f.endsWith(".d.ts")
const mainEntry = join(SRC, "main.tsx")

// vitest 的 setupFiles 不参与运行时 import 图，但它们是入口（否则 test-setup.ts 会被误报）
const configRoots = []
const vitestCfg = join(ROOT, "vitest.config.ts")
if (existsSync(vitestCfg)) {
  const m = readFileSync(vitestCfg, "utf8").match(/setupFiles\s*:\s*\[([^\]]*)\]/)
  if (m) {
    for (const s of m[1].matchAll(/['"]([^'"]+)['"]/g)) {
      const p = resolve(ROOT, s[1])
      if (existsSync(p)) configRoots.push(p)
    }
  }
}

const roots = all.filter(
  (f) => isTest(f) || f === mainEntry || configRoots.includes(f),
)
if (!existsSync(mainEntry)) {
  console.error("✗ 找不到入口 src/main.tsx，无法做可达性分析")
  process.exit(2)
}

const reachable = new Set()
const queue = [...roots]
while (queue.length) {
  const file = queue.pop()
  if (reachable.has(file)) continue
  reachable.add(file)
  for (const spec of importsOf(file)) {
    const target = resolveSpec(spec, file)
    if (target && !reachable.has(target)) queue.push(target)
  }
}

const dead = all
  .filter((f) => !isDecl(f) && !reachable.has(f))
  .map((f) => relative(ROOT, f))
  .filter((rel) => !isAllowed(rel))
  .sort()

if (dead.length === 0) {
  console.log(`✓ 无死模块（分析了 ${all.length} 个文件，从 ${roots.length} 个入口可达）`)
  process.exit(0)
}

console.log(`✗ 发现 ${dead.length} 个不可达模块：\n`)
for (const f of dead) console.log("  " + f)
console.log(
  "\n这些文件没有任何入口能到达。要么接上，要么删掉；若确实需要保留，" +
    "请加进本文件顶部的 ALLOWLIST 并写明原因。"
)
if (ALLOWLIST.size) {
  console.log(`\n（ALLOWLIST 中已豁免 ${ALLOWLIST.size} 个，均为有意保留）`)
}
process.exit(process.argv.includes("--list") ? 0 : 1)
