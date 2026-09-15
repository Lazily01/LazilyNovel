import { useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { Loader2, Search, Tags } from "lucide-react"
import {
  fetchEncyclopediaEntries,
  listEntityOverrides,
} from "../api/client"
import type { EntityOverride } from "../api/types"
import { useEntityCardStore } from "../stores/entityCardStore"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { cn } from "../lib/utils"

/**
 * 百科 — 设定档案库（2026-09-14 重构）。
 *
 * 与旧版（1118 行）的差异：
 * - 首屏两层：精选层（出场 ≥N 章的实体按 主角团/核心地点/关键概念 浮上来）+ 完整档案库；
 * - 排序：出场最多（默认）/ 首次出现 / 最近出现 / 名称分组（首字分组）；
 * - 分类收敛：六个固定类 + 我的修正；「世界观」「更多分类」收进右上工具位；
 * - 详情走 EntityCardDrawer（openEntityCard，与旧版同一出口）；
 * - 世界结构重建工具不在本页——它已由「地图」页承载。
 */
type Cat = "all" | "person" | "location" | "item" | "org" | "concept" | "overrides"
type Sort = "first" | "count" | "recent" | "name"

type Entry = {
  name: string
  type: string
  category: string
  definition: string
  first_chapter: number
  last_chapter?: number
  chapter_count?: number
}

const CAT_META: Record<string, { label: string; color: string }> = {
  person: { label: "人物", color: "#3b82f6" },
  location: { label: "地点", color: "#10b981" },
  item: { label: "物品", color: "#f59e0b" },
  org: { label: "组织", color: "#8b5cf6" },
  concept: { label: "概念", color: "#ec4899" },
}
const OVERRIDE_LABELS: Record<string, string> = {
  alias_merge: "别名合并",
  alias_split: "别名拆分",
  entity_rename: "实体改名",
  concept_rename: "概念改名",
  concept_recategory: "概念重分类",
  concept_delete: "概念删除",
}
// 精选层阈值（出场章数下限）
const FEATURED_MIN = { person: 9, location: 5, concept: 10, item: 0, org: 0 } as const

export default function EncyclopediaPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const openEntityCard = useEntityCardStore((s) => s.openCard)

  const [entries, setEntries] = useState<Entry[]>([])
  const [overrides, setOverrides] = useState<EntityOverride[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [cat, setCat] = useState<Cat>("all")
  const [sort, setSort] = useState<Sort>("count")
  const [search, setSearch] = useState("")
  const [showTagDd, setShowTagDd] = useState(false)
  const [worldView, setWorldView] = useState(false)

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    void Promise.allSettled([
      fetchEncyclopediaEntries(novelId),
      listEntityOverrides(novelId),
    ]).then(([en, ov]) => {
      if (cancelled) return
      if (en.status === "fulfilled") setEntries(en.value.entries)
      else setError("百科数据加载失败")
      if (ov.status === "fulfilled") setOverrides(ov.value.overrides)
      setLoading(false)
    })
    return () => { cancelled = true }
  }, [novelId])

  const catCount = useMemo(() => {
    const m: Record<string, number> = { all: entries.length, person: 0, location: 0, item: 0, org: 0, concept: 0 }
    for (const e of entries) if (m[e.type] != null) m[e.type]++
    return m
  }, [entries])

  const tagList = useMemo(() => {
    const m = new Map<string, number>()
    for (const e of entries) {
      const c = e.category
      if (!c || c === e.type || c === "世界观") continue // 顶层分类与世界观不算标签
      m.set(c, (m.get(c) ?? 0) + 1)
    }
    const sorted = [...m.entries()].sort((a, b) => b[1] - a[1])
    return { high: sorted.filter(([, n]) => n >= 3), low: sorted.filter(([, n]) => n < 3) }
  }, [entries])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return entries.filter((e) => {
      if (worldView) return e.category === "世界观"
      if (cat !== "all" && e.type !== cat) return false
      if (q && !e.name.toLowerCase().includes(q) && !e.definition.toLowerCase().includes(q)) return false
      return true
    })
  }, [entries, cat, search, worldView])

  // 精选层（仅全部 + 非世界观视图）
  const featured = useMemo(() => {
    if (cat !== "all" || worldView) return []
    return entries.filter((e) => {
      const min = FEATURED_MIN[e.type as keyof typeof FEATURED_MIN] ?? 0
      return min > 0 && (e.chapter_count ?? 0) >= min
    })
  }, [entries, cat, worldView])

  const archiveList = useMemo(() => {
    if (cat === "all" && !worldView) {
      // 精选层已展示的实体，档案库不重复平铺
      const featNames = new Set(featured.map((f) => f.name))
      return filtered.filter((e) => !featNames.has(e.name))
    }
    return filtered
  }, [filtered, featured, cat, worldView])

  const sorted = useMemo(() => {
    const list = [...archiveList]
    if (sort === "count") list.sort((a, b) => (b.chapter_count ?? 0) - (a.chapter_count ?? 0))
    else if (sort === "recent") list.sort((a, b) => (b.last_chapter ?? b.first_chapter) - (a.last_chapter ?? a.first_chapter))
    else if (sort === "name") list.sort((a, b) => a.name.localeCompare(b.name, "zh-Hans-CN"))
    else list.sort((a, b) => a.first_chapter - b.first_chapter)
    return list
  }, [archiveList, sort])

  const nameGroups = useMemo(() => {
    if (sort !== "name") return []
    const groups: { ch: string; items: Entry[] }[] = []
    for (const e of sorted) {
      const first = e.name.slice(0, 1)
      const last = groups[groups.length - 1]
      if (last && last.ch === first) last.items.push(e)
      else groups.push({ ch: first, items: [e] })
    }
    return groups
  }, [sorted])

  if (loading) {
    return <div className="flex h-64 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }
  if (error) {
    return <div className="flex h-64 items-center justify-center text-sm text-stone-400">{error}</div>
  }

  const byCount = (a: Entry, b: Entry) => (b.chapter_count ?? 0) - (a.chapter_count ?? 0)
  const featuredGroups = [
    { title: "主角团", s: "出场 ≥ 9 章 · 点击查看档案", list: featured.filter((e) => e.type === "person").sort(byCount) },
    { title: "核心地点", s: "出场 ≥ 5 章 · 点击查看档案", list: featured.filter((e) => e.type === "location").sort(byCount) },
    { title: "关键概念", s: "贯穿全书的设定", list: featured.filter((e) => e.type === "concept").sort(byCount) },
  ].filter((g) => g.list.length)

  return (
    <div className="px-6 py-5">
      {/* 页头 */}
      <header className="mb-4 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">设定集 · 百科</p>
          <h1 className="mt-0.5 font-display text-2xl font-bold text-stone-900">百科</h1>
          <p className="mt-1 max-w-[65ch] text-[13px] text-stone-500">这本书里的每个人、每个地方、每件东西，逐章整理成档案。出场越多的越靠前，点击查看档案。</p>
        </div>
        <div className="flex items-center gap-2.5">
          <label className="flex w-56 items-center gap-2 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5 focus-within:ring-2 focus-within:ring-emerald-600/30">
            <Search size={13} className="shrink-0 text-stone-400" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索名称、描述…"
              aria-label="搜索百科"
              className="w-full bg-transparent text-xs text-stone-800 outline-none placeholder:text-stone-400"
            />
          </label>
          <div className="relative">
            <button
              onClick={() => setShowTagDd((v) => !v)}
              className={cn("inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs transition",
                showTagDd ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700" : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-500 hover:border-[var(--c-text-faint)]")}
            >
              <Tags size={12} /> 标签
            </button>
            {showTagDd && (
              <div className="absolute right-0 top-full z-30 mt-1.5 w-60 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-2 shadow-xl">
                <p className="px-2 pb-1.5 pt-1 text-[10px] tracking-wider text-stone-400">自动标签 · 按条目数</p>
                {tagList.high.map(([c, n]) => (
                  <button
                    key={c}
                    onClick={() => { setSearch(c); setShowTagDd(false) }}
                    className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs text-stone-600 hover:bg-[var(--c-surface-soft)]"
                  >
                    {c}<span className="ml-auto text-[10px] text-stone-400">{n}</span>
                  </button>
                ))}
                {tagList.low.length > 0 && (
                  <>
                    <p className="px-2 pb-1 pt-2 text-[10px] text-stone-300">低频标签（自动归并）</p>
                    <p className="px-2 text-[11px] text-stone-400">{tagList.low.map(([c]) => c).join("、")}</p>
                  </>
                )}
                {tagList.high.length === 0 && <p className="px-2 py-2 text-xs text-stone-400">暂无标签</p>}
              </div>
            )}
          </div>
          <button
            onClick={() => setWorldView((v) => !v)}
            className={cn("inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs transition",
              worldView ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700" : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-500 hover:border-[var(--c-text-faint)]")}
          >
            世界观
          </button>
          <div className="text-right">
            <p className="font-display text-[26px] font-semibold leading-none text-stone-900">{entries.length}</p>
            <p className="text-[10px] text-stone-400">条目总数</p>
          </div>
        </div>
      </header>

      {/* 分类 chips */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {([["all", "全部"], ["person", "人物"], ["location", "地点"], ["item", "物品"], ["org", "组织"], ["concept", "概念"]] as const).map(([v, label]) => {
          const meta = CAT_META[v]
          const on = !worldView && cat === v
          return (
            <button
              key={v}
              onClick={() => { setCat(v); setWorldView(false) }}
              className={cn("inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition",
                on ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-500 hover:border-[var(--c-text-faint)]")}
            >
              {meta && <span className="size-[7px] rounded-full" style={{ background: meta.color }} />}
              {label}<span className="text-[10px] opacity-70">{catCount[v] ?? 0}</span>
            </button>
          )
        })}
        <span className="mx-1 h-4 w-px bg-[var(--c-border)]" />
        <button
          onClick={() => { setCat("overrides"); setWorldView(false) }}
          className={cn("inline-flex items-center gap-1.5 rounded-full border border-dashed px-3 py-1 text-xs transition",
            cat === "overrides" ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-500 hover:border-[var(--c-text-faint)]")}
        >
          我的修正<span className="text-[10px] opacity-70">{overrides.length}</span>
        </button>
      </div>

      {/* 我的修正视图 */}
      {cat === "overrides" ? (
        <OverridesList overrides={overrides} />
      ) : (
        <>
          {/* 排序行 */}
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <span className="text-[11px] text-stone-400">排序</span>
            {([["count", "出场最多"], ["first", "首次出现"], ["recent", "最近出现"], ["name", "名称分组"]] as const).map(([v, label]) => (
              <button
                key={v}
                onClick={() => setSort(v)}
                className={cn("rounded-full border px-3 py-1 text-xs transition",
                  sort === v ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-500 hover:border-[var(--c-text-faint)]")}
              >
                {label}
              </button>
            ))}
            <span className="ml-2 text-[11px] text-stone-400">
              {sort === "count" && "默认按出场章数从多到少 · 最重要的排最前"}
              {sort === "first" && "按故事顺序 · 越靠前越早登场"}
              {sort === "recent" && "按最后一次出场排 · 最近写到谁了"}
              {sort === "name" && "按名称首字分组"}
            </span>
          </div>

          {/* 精选层 */}
          {featuredGroups.length > 0 && (
            <div className="mb-8">
              {featuredGroups.map((g) => (
                <div key={g.title} className="mb-5">
                  <div className="mb-2 flex items-baseline gap-2.5">
                    <h2 className="font-display text-[17px] font-semibold text-stone-900">{g.title}</h2>
                    <span className="h-px flex-1 bg-[var(--c-border)] opacity-70" />
                    <span className="text-[11px] text-stone-400">{g.s}</span>
                  </div>
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-2.5">
                    {g.list.map((e) => <EntryCard key={e.name} e={e} featured onOpen={() => openEntityCard(e.name, e.type as "person" | "location" | "item" | "org")} />)}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 档案库 */}
          <div>
            <div className="mb-2 flex items-baseline gap-2.5">
              <h2 className="font-display text-[17px] font-semibold text-stone-900">
                {worldView ? "世界观设定" : cat === "all" ? "其余条目" : CAT_LABEL(cat)}
              </h2>
              <span className="h-px flex-1 bg-[var(--c-border)] opacity-70" />
              <span className="text-[11px] text-stone-400">
                {sort === "name" ? "按名称首字分组" : `${sorted.length} 条`}
              </span>
            </div>
            {sorted.length === 0 ? (
              <p className="py-6 text-sm text-stone-400">没有匹配的条目</p>
            ) : sort === "name" ? (
              <div>
                {nameGroups.map((g) => (
                  <div key={g.ch} className="grid grid-cols-[40px_1fr] gap-3">
                    <div className="sticky top-0 h-fit py-2 text-center font-display text-[16px] font-semibold text-stone-400">{g.ch}</div>
                    <div className="grid grid-cols-[repeat(auto-fill,minmax(230px,1fr))] gap-2 py-2">
                      {g.items.map((e) => <EntryCard key={e.name} e={e} onOpen={() => openEntityCard(e.name, e.type as "person" | "location" | "item" | "org")} />)}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(230px,1fr))] gap-2 pt-1">
                {sorted.map((e) => <EntryCard key={e.name} e={e} onOpen={() => openEntityCard(e.name, e.type as "person" | "location" | "item" | "org")} />)}
              </div>
            )}
          </div>
        </>
      )}

      {/* 详情抽屉 */}
      {novelId && <EntityCardDrawer novelId={novelId} />}
    </div>
  )
}

function CAT_LABEL(cat: string): string {
  return ({ person: "人物", location: "地点", item: "物品", org: "组织", concept: "概念" } as Record<string, string>)[cat] ?? cat
}

// ─── 词条卡片 ───────────────────────────────────────────────────────────────
function EntryCard({ e, featured, onOpen }: {
  e: Entry
  featured?: boolean
  onOpen: () => void
}) {
  const meta = CAT_META[e.type]
  const count = e.chapter_count ?? 0
  const last = e.last_chapter ?? e.first_chapter
  if (featured) {
    return (
      <button
        onClick={onOpen}
        className="rounded-[10px] border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-left transition hover:-translate-y-px hover:shadow-lg hover:shadow-stone-900/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
      >
        <span className="flex items-center gap-2">
          <span className="size-2 rounded-full" style={{ background: meta?.color }} />
          <span className="min-w-0 flex-1 truncate font-display text-[15px] font-semibold text-stone-900">{e.name}</span>
          <span className="rounded-full bg-[var(--c-brand-faint)] px-2 py-px text-[10px] font-medium text-emerald-700">主要</span>
          <span className="shrink-0 rounded-full bg-[var(--c-surface-soft)] px-2 py-px text-[10px] text-stone-500">{meta?.label ?? e.type}</span>
        </span>
        <span className="mt-1 block truncate text-xs text-stone-500">{e.definition || "暂无描述"}</span>
        <span className="mt-2 flex gap-3 text-[10.5px] text-stone-400">
          <span>出场 <b className="font-medium text-stone-600">{count}</b> 章</span>
          <span>首现 <b className="font-medium text-stone-600">第{e.first_chapter}章</b></span>
          <span>最近 <b className="font-medium text-stone-600">第{last}章</b></span>
        </span>
      </button>
    )
  }
  return (
    <button
      onClick={onOpen}
      className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5 text-left transition hover:border-[var(--c-brand)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
    >
      <span className="flex items-center gap-2">
        <span className="size-[7px] shrink-0 rounded-full" style={{ background: meta?.color ?? "#a8a29e" }} />
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-stone-800">{e.name}</span>
        <span className="shrink-0 rounded-full bg-[var(--c-surface-soft)] px-2 py-px text-[10px] text-stone-500">{meta?.label ?? e.type}</span>
      </span>
      <span className="mt-1 block truncate text-[11.5px] text-stone-500">{e.definition || "暂无描述"}</span>
      <span className="mt-1.5 flex gap-2.5 text-[10px] text-stone-400">
        <span>首现 第{e.first_chapter}章</span>
        <span>出场 {count} 章</span>
      </span>
    </button>
  )
}

// ─── 我的修正列表 ───────────────────────────────────────────────────────────
function OverridesList({ overrides }: { overrides: EntityOverride[] }) {
  if (overrides.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-[var(--c-border)] px-4 py-6 text-center text-sm text-stone-400">
        还没有人工修正记录。在地图页的世界结构编辑器里合并别名、改名后，记录会出现在这里。
      </p>
    )
  }
  return (
    <div className="overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]">
      {overrides.map((o, i) => (
        <div key={o.id} className={cn(
          "flex items-center gap-3 px-4 py-2.5 text-xs",
          i !== overrides.length - 1 && "border-b border-dashed border-[var(--c-border)]",
        )}>
          <span className="shrink-0 rounded-full bg-[var(--c-surface-soft)] px-2 py-px text-[10px] text-stone-500">
            {OVERRIDE_LABELS[o.override_type] ?? o.override_type}
          </span>
          <span className="min-w-0 flex-1 truncate text-stone-700">
            {o.override_json.canonical ?? o.override_json.members?.join("、") ?? o.override_key}
          </span>
          <span className="shrink-0 text-[10px] text-stone-400">{o.created_at?.slice(0, 10)}</span>
        </div>
      ))}
    </div>
  )
}
