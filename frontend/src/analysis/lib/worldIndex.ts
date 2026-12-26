import { useEffect, useState } from "react"
import { fetchTimelineData, fetchForeshadowing, type ForeshadowingItem, type TrailPoint } from "../api/client"
import { getBlueprint, type BlueprintResponse, type BlueprintForeshadowing } from "../../lib/api/blueprint"
import { listChapters, type Chapter } from "../../lib/api/chapters"
import { getHealthReport, type HealthReport } from "../../lib/api/health"
import { getOutline, type OutlineNode } from "../../lib/api/outlines"

export interface StoryEvent {
  id?: string | number
  chapter: number
  summary: string
  type: string
  is_major?: boolean
  emotional_tone?: string
  participants?: string[]
  actor?: string
  location?: string
  evidence?: string
}
export type Thread = ForeshadowingItem & { key: string; points: TrailPoint[] }
export interface BookChapter {
  number: number
  title: string
  words: number
  volume: string
  state: "written" | "empty" | "draft" | "planned"
  plan: string
  outline: string
  events: StoryEvent[]
  actual: string
}
export interface BookIndex {
  rows: BookChapter[]
  threads: Thread[]
  seeds: BlueprintForeshadowing[]
  health?: HealthReport
  hidden: string[]
  target: number
  errors: string[]
}
export const pointLabel = { planted: "埋设", advanced: "推进", paid_off: "回收", review: "待核实" }
export const isPaid = (f: Thread) => f.status === "paid_off"
export function threadPath(id: string, f: Thread, chapter?: number) {
  const params = new URLSearchParams({ clue: f.key, view: "detail" })
  if (chapter) params.set("chapter", String(chapter))
  return "/foreshadowing/" + id + "?" + params
}

export function makeThreads(list: ForeshadowingItem[], drafts: Set<number>): Thread[] {
  return list.flatMap((f, i) => {
    const first = f.first_chapter
    if (drafts.has(first)) return []
    const fallback: TrailPoint[] = []
    if (first > 0) fallback.push({ chapter: first, kind: "planted", quote: "", summary: f.content })
    if (f.last_payoff_chapter && f.status === "paid_off")
      fallback.push({
        chapter: f.last_payoff_chapter,
        kind: "paid_off",
        quote: f.payoff_evidence || "",
        summary: f.resolution || "",
      })
    else if (f.last_chapter > first)
      fallback.push({ chapter: f.last_chapter, kind: "advanced", quote: "", summary: "" })
    const points = (f.trail?.length ? f.trail : fallback)
      .filter((p) => p.chapter > 0 && !drafts.has(p.chapter))
      .map((p) => (p.kind === "paid_off" && f.status !== "paid_off" ? { ...p, kind: "review" as const } : p))
    if (!points.length) return []
    const invalidPayoff = f.last_payoff_chapter && drafts.has(f.last_payoff_chapter)
    return [
      {
        ...f,
        status: invalidPayoff ? "pending" : f.status,
        key: f.canonical_id || [first, f.name, i].join(":"),
        points,
      },
    ]
  })
}

// 只按明确的章号拆分建书规划；不把现稿的章节摘要冒充原计划。
export function numberedPlans(mainline?: Record<string, string>) {
  const result = new Map<number, string>()
  for (const part of Object.values(mainline ?? {})) {
    if (typeof part !== "string") continue
    const found = [...part.matchAll(/(?:^|[。！？；\n])\s*第\s*([0-9]+)\s*章[，、：:\s]+/g)]
    found.forEach((m, i) => {
      const n = Number(m[1])
      const text = part.slice((m.index ?? 0) + m[0].length, found[i + 1]?.index).trim()
      if (n > 0 && text) result.set(n, text)
    })
  }
  return result
}

export function narrativeEvents(row: BookChapter, hidden: string[]) {
  const visible = row.events.filter((e) => !hidden.includes(e.type) && !!e.summary)
  const actions = visible.filter((e) => !["关系变化", "组织变动"].includes(e.type))
  return actions.length ? actions : visible
}

export function buildIndex(
  chapters: Chapter[],
  nodes: OutlineNode[],
  data: BlueprintResponse | undefined,
  health: HealthReport | undefined,
  raw: ForeshadowingItem[],
  events: StoryEvent[],
  hidden: string[],
  errors: string[],
): BookIndex {
  const drafts = new Set(health?.drafts?.map((x) => x.number))
  const plans = numberedPlans(data?.bible?.mainline)
  const spec = data?.blueprint?.spec
  const seeds = (
    data?.blueprint?.foreshadowing?.length
      ? data.blueprint.foreshadowing
      : ((data?.bible?.foreshadowing_plan ?? []) as BlueprintForeshadowing[])
  ).filter((f) => !!f.seed)
  const entries = new Map<number, BookChapter>()
  const ensure = (n: number) => {
    if (!entries.has(n))
      entries.set(n, {
        number: n,
        title: "",
        words: 0,
        volume: "",
        state: "planned",
        plan: plans.get(n) || "",
        outline: "",
        actual: "",
        events: [],
      })
    return entries.get(n)!
  }
  const refs = new Map<string, number>()
  for (const a of data?.blueprint?.acts ?? []) {
    for (const c of [...(a.chapters ?? []), ...(a.volumes ?? []).flatMap((v) => v.chapters ?? [])]) {
      if (!c.number || c.number <= 0) continue
      if (c.chapter_id) refs.set(c.chapter_id, c.number)
      const r = ensure(c.number)
      r.title ||= c.name || ""
      r.plan ||= c.summary || c.goal || ""
      r.volume ||= a.name || ""
    }
  }
  const children = new Map<string | null, OutlineNode[]>()
  for (const node of nodes) {
    const group = children.get(node.parentId) ?? []
    group.push(node)
    children.set(node.parentId, group)
  }
  let seq = 0
  const walk = (pid: string | null, volume: string) => {
    for (const child of (children.get(pid) ?? []).sort((a, b) => a.order - b.order)) {
      if (children.has(child.id)) {
        walk(child.id, child.text)
        continue
      }
      const match = child.text.match(/^第\s*(\d+)\s*章/)
      const n = refs.get(child.id) || Number(match?.[1]) || seq + 1
      seq = Math.max(seq, n)
      const row = ensure(n)
      const [name, ...summary] = child.text.split(/[：:]/)
      row.volume = volume
      row.title = name.replace(/^第\s*[一二三四五六七八九十百千0-9]+\s*章\s*/, "").trim() || row.title
      row.outline = summary.join("：").trim()
    }
  }
  walk(null, "")
  for (const n of plans.keys()) ensure(n)
  for (const seed of seeds) {
    for (const n of [seed.setup_chapter, ...(seed.echo_chapters ?? []), seed.payoff_chapter])
      if (typeof n === "number" && n > 0) ensure(n)
  }
  for (const c of chapters) {
    const row = ensure(c.chapter_number)
    row.words = c.word_count ?? 0
    row.title = c.title || row.title
    row.state = drafts.has(row.number) ? "draft" : row.words > 0 ? "written" : "empty"
  }
  // 工作台的版本化状态优先，检查接口不可用时也能识别占位稿。
  for (const chapter of data?.chapter_states ?? []) {
    if (!chapter.state) continue
    const row = ensure(chapter.number)
    row.state = chapter.state
    row.title = chapter.title || row.title
    row.words = chapter.words
    if (chapter.state === "draft") drafts.add(row.number)
    else drafts.delete(row.number)
  }
  const pending = data?.blueprint?.progress?.next_chapter
  if (pending && pending > 0 && pending <= Number(spec?.total_chapters || 0)) ensure(pending)
  for (const e of events) {
    if (e.chapter <= 0 || drafts.has(e.chapter)) continue
    const r = ensure(e.chapter)
    r.events.push(e)
  }
  const threads = makeThreads(raw, drafts)
  for (const thread of threads) for (const p of thread.points) ensure(p.chapter)
  const target = Number(spec?.total_chapters || data?.bible?.total_chapters || 0)
  // 仅实体化已有章节或明确的计划节点，避免长篇目标字数撑出成千上万空行。
  const rows = [...entries.values()].sort((a, b) => a.number - b.number)
  let vol = ""
  for (const row of rows) {
    const plot = narrativeEvents(row, hidden)
    const chosen =
      plot.length <= 4
        ? plot
        : [
            plot[0],
            ...plot
              .slice(1, -2)
              .filter((e) => e.is_major)
              .slice(0, 1),
            ...plot.slice(-2),
          ]
    row.actual = chosen.map((e) => e.summary).join("；")
    vol = row.volume || vol
    row.volume = vol || "章节目录"
  }
  return { rows, threads, seeds, hidden, health, target, errors }
}

async function loadIndex(id: string) {
  const n = Number(id)
  const [catalog, outline, bp, report, clues, tl] = await Promise.allSettled([
    listChapters(n, { withContent: false }),
    getOutline(n),
    getBlueprint(n, true),
    getHealthReport(n),
    fetchForeshadowing(id),
    fetchTimelineData(id),
  ])
  const errors: string[] = []
  function read<T>(r: PromiseSettledResult<T>, label: string) {
    if (r.status === "fulfilled") return r.value
    errors.push(label)
  }
  const timeline = read(tl, "剧情事件") as { events?: StoryEvent[]; suggested_hidden_types?: string[] } | undefined
  return buildIndex(
    read(catalog, "目录") ?? [],
    read(outline, "章纲")?.nodes ?? [],
    read(bp, "蓝图"),
    read(report, "检查"),
    read(clues, "线索")?.foreshadowing ?? [],
    timeline?.events ?? [],
    timeline?.suggested_hidden_types ?? ["角色登场", "物品交接"],
    errors,
  )
}

export function useBookIndex(id: string) {
  const [index, setIndex] = useState<{ id: string; book: BookIndex }>()
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    loadIndex(id).then((book) => {
      if (active) setIndex({ id, book })
    })
    return () => {
      active = false
    }
  }, [id, attempt])
  return { book: index?.id === id ? index.book : undefined, retry: () => setAttempt((v) => v + 1) }
}

// 只提示计划原句与其他章节事件的直接文字重合，不推断剧情已兑现。
export function similarChapter(current: BookChapter, rows: BookChapter[]) {
  const tokens = (s: string) => new Set([...s.matchAll(/(?=([\p{L}\p{N}]{5}))/gu)].map((m) => m[1]))
  const contains = (p: string, e: string) => [...tokens(p)].find((t) => e.includes(t))
  for (const other of rows) {
    if (current === other) continue
    for (const [plan, actual] of [
      [current, other],
      [other, current],
    ]) {
      if (!plan.plan || !actual.actual || (plan.actual && contains(plan.plan, plan.actual))) continue
      const same = contains(plan.plan, actual.actual)
      if (same)
        return {
          number: other.number,
          reason: "第 " + plan.number + " 章计划与第 " + actual.number + " 章记录均出现“" + same + "”。",
        }
    }
  }
  return null
}
