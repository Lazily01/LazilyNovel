import { useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { Globe2, LayoutGrid, Loader2, Rows3, Search, Tags } from "lucide-react"
import {
  deleteEntityOverride,
  fetchEncyclopediaEntries,
  listEntityOverrides,
} from "../api/client"
import type { EntityOverride, EntityType } from "../api/types"
import { useEntityCardStore } from "../stores/entityCardStore"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { MyEditsPanel } from "../components/shared/MyEditsPanel"
import { WorldLocationsPanel } from "./WorldHubPage"
import { cn } from "../lib/utils"

/**
 * 百科 — Notion 式结构化世界档案库 + 右滑 Side Peek 详查。
 *
 * 改造重点（融合方向 C）：
 * - 默认表格数据库视图（可切换卡片视图），点击任意词条（含概念）统一滑出右侧 Side Peek；
 * - 自动把分号键值对（如「核心恐惧：…；说话节奏：…」）解析为紧凑属性标签，告别生硬字符串堆砌；
 * - 移除重复的「世界观」切换按钮与「其余条目」幽灵分段，用语义 token 兼容原稿纸/羊皮纸/夜读黑。
 */
type Cat = "all" | "person" | "location" | "item" | "org" | "concept" | "locations" | "overrides"
type Sort = "first" | "count" | "recent" | "name"
type LayoutView = "table" | "cards"

type Entry = {
  name: string
  type: string
  category: string
  definition: string
  first_chapter: number
  last_chapter?: number
  chapter_count?: number
}

interface ParsedField {
  label: string
  value: string
}

function parseDefinitionFields(def: string): ParsedField[] {
  const clean = (def || "").trim()
  if (!clean) return []
  const parts = clean.split(/[；;\n]+/).map((s) => s.trim()).filter(Boolean)
  if (parts.length <= 1 && !clean.includes("：")) return []
  const fields: ParsedField[] = []
  for (const part of parts) {
    const idx = part.indexOf("：")
    if (idx > 0 && idx <= 10) {
      fields.push({ label: part.slice(0, idx).trim(), value: part.slice(idx + 1).trim() })
    }
  }
  return fields
}

const CAT_META: Record<string, { label: string; dot: string; badge: string }> = {
  person: {
    label: "人物",
    dot: "#8a5a32",
    badge: "bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]",
  },
  location: {
    label: "地点",
    dot: "#2f6b48",
    badge: "bg-success-50/80 text-success-700",
  },
  item: {
    label: "物品",
    dot: "#9b6829",
    badge: "bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]",
  },
  org: {
    label: "组织",
    dot: "#6b5542",
    badge: "bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]",
  },
  concept: {
    label: "概念",
    dot: "#7d7467",
    badge: "bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]",
  },
}
const FEATURED_MIN = { person: 9, location: 5, concept: 10, item: 0, org: 0 } as const

export default function EncyclopediaPage({ initialView = "all" }: { initialView?: "all" | "locations" } = {}) {
  const { novelId } = useParams<{ novelId: string }>()
  const openEntityCard = useEntityCardStore((s) => s.openCard)
  const activeEntityName = useEntityCardStore((s) => s.current?.name ?? null)

  const [entries, setEntries] = useState<Entry[]>([])
  const [overrides, setOverrides] = useState<EntityOverride[]>([])
  const [overridesFailed, setOverridesFailed] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [cat, setCat] = useState<Cat>(initialView)
  const [sort, setSort] = useState<Sort>("count")
  const [layout, setLayout] = useState<LayoutView>("table")
  const [search, setSearch] = useState("")
  const [showTagDd, setShowTagDd] = useState(false)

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
      if (ov.status === "fulfilled") {
        setOverrides(ov.value.overrides)
        setOverridesFailed(false)
      } else {
        // 取数失败必须留痕：否则「我的修正」会显示空态，把加载失败谎报成没有数据。
        setOverrides([])
        setOverridesFailed(true)
      }
      setLoading(false)
    })
    return () => { cancelled = true }
  }, [novelId])

  /** 撤销一条人工修正。失败向上抛，由 MyEditsPanel 统一提示。 */
  const undoOverride = async (id: number) => {
    if (!novelId) return
    await deleteEntityOverride(novelId, id)
    setOverrides((prev) => prev.filter((o) => o.id !== id))
  }

  /**
   * 修正记录里只有名字、没有实体类型（见 EntityOverride.override_json），
   * 而 openCard 需要 (name, type) —— 类型从百科条目表反查。
   * 查不到说明该实体已不在百科里（典型是已删除的概念），此时不打开：
   * 弹一个必然 404 的档案比什么都不做更糟。
   */
  const openEntityByName = (name: string) => {
    const hit = entries.find((e) => e.name === name)
    if (!hit) return
    openEntityCard(name, hit.type as EntityType)
  }

  const catCount = useMemo(() => {
    const m: Record<string, number> = { all: entries.length, person: 0, location: 0, item: 0, org: 0, concept: 0 }
    for (const e of entries) if (m[e.type] != null) m[e.type]++
    return m
  }, [entries])

  const tagList = useMemo(() => {
    const m = new Map<string, number>()
    for (const e of entries) {
      const c = e.category
      if (!c || c === e.type) continue
      m.set(c, (m.get(c) ?? 0) + 1)
    }
    const sorted = [...m.entries()].sort((a, b) => b[1] - a[1])
    return { high: sorted.filter(([, n]) => n >= 2), low: sorted.filter(([, n]) => n < 2) }
  }, [entries])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return entries.filter((e) => {
      if (cat !== "all" && e.type !== cat) return false
      if (q && !e.name.toLowerCase().includes(q) && !e.definition.toLowerCase().includes(q) && !e.category.toLowerCase().includes(q)) return false
      return true
    })
  }, [entries, cat, search])

  const featured = useMemo(() => {
    if (cat !== "all" || layout === "table") return []
    return entries.filter((e) => {
      const min = FEATURED_MIN[e.type as keyof typeof FEATURED_MIN] ?? 0
      return min > 0 && (e.chapter_count ?? 0) >= min
    })
  }, [entries, cat, layout])

  const archiveList = useMemo(() => {
    if (cat === "all" && layout === "cards" && featured.length > 0) {
      const featNames = new Set(featured.map((f) => f.name))
      return filtered.filter((e) => !featNames.has(e.name))
    }
    return filtered
  }, [filtered, featured, cat, layout])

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
      <header className="mb-4 flex flex-wrap items-end justify-between gap-4 border-b border-[var(--c-border)] pb-4">
        <div>
          <p className="text-[11px] font-semibold tracking-[0.06em] text-[var(--c-brand)]">设定数据库</p>
          <h1 className="mt-0.5 font-display text-2xl font-bold text-[var(--c-text)]">全书百科</h1>
          <p className="mt-1 max-w-[65ch] text-[13px] text-[var(--c-text-soft)]">
            人物、地点、物品与世界规则统一编目；点击任一词条从右侧展开 Side Peek 详查。
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <label className="flex w-56 items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5 focus-within:border-[var(--c-brand)] focus-within:ring-2 focus-within:ring-[var(--c-brand)]/20">
            <Search size={13} className="shrink-0 text-[var(--c-text-mute)]" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索名称、属性、描述…"
              aria-label="搜索百科"
              className="w-full bg-transparent text-xs text-[var(--c-text)] outline-none placeholder:text-[var(--c-text-mute)]"
            />
          </label>
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowTagDd((v) => !v)}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs transition",
                showTagDd
                  ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]"
                  : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)]",
              )}
            >
              <Tags size={12} /> 细类标签
            </button>
            {showTagDd && (
              <div className="absolute right-0 top-full z-30 mt-1.5 w-60 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-2 shadow-xl">
                <p className="px-2 pb-1.5 pt-1 text-[11px] font-semibold text-[var(--c-text-mute)]">自动标签 · 按条目数</p>
                {tagList.high.map(([c, n]) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => { setSearch(c); setShowTagDd(false) }}
                    className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs text-[var(--c-text-soft)] hover:bg-[var(--c-surface-soft)] hover:text-[var(--c-text)]"
                  >
                    <span className="truncate">{c}</span>
                    <span className="ml-auto text-[11px] tabular-nums text-[var(--c-text-mute)]">{n}</span>
                  </button>
                ))}
                {tagList.low.length > 0 && (
                  <>
                    <p className="px-2 pb-1 pt-2 text-[11px] text-[var(--c-text-mute)]">其余细类</p>
                    <p className="px-2 text-[11px] text-[var(--c-text-soft)]">{tagList.low.map(([c]) => c).join("、")}</p>
                  </>
                )}
                {tagList.high.length === 0 && tagList.low.length === 0 && <p className="px-2 py-2 text-xs text-[var(--c-text-mute)]">暂无细类标签</p>}
              </div>
            )}
          </div>
          <div className="inline-flex h-8 items-center rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-0.5" role="group" aria-label="视图切换">
            <button
              type="button"
              onClick={() => setLayout("table")}
              aria-pressed={layout === "table"}
              className={cn(
                "inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs transition",
                layout === "table" ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-xs" : "text-[var(--c-text-mute)] hover:text-[var(--c-text)]",
              )}
            >
              <Rows3 size={12} /> 表格
            </button>
            <button
              type="button"
              onClick={() => setLayout("cards")}
              aria-pressed={layout === "cards"}
              className={cn(
                "inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs transition",
                layout === "cards" ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-xs" : "text-[var(--c-text-mute)] hover:text-[var(--c-text)]",
              )}
            >
              <LayoutGrid size={12} /> 卡片
            </button>
          </div>
          <div className="pl-2 text-right">
            <p className="font-display text-[24px] font-semibold tabular-nums leading-none text-[var(--c-text)]">{entries.length}</p>
            <p className="mt-0.5 text-[11px] text-[var(--c-text-mute)]">词条总数</p>
          </div>
        </div>
      </header>

      {/* 分类 chips */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {([["all", "全部"], ["person", "人物"], ["location", "地点"], ["item", "物品"], ["org", "组织"], ["concept", "概念"]] as const).map(([v, label]) => {
          const meta = CAT_META[v]
          const on = cat === v
          return (
            <button
              key={v}
              type="button"
              onClick={() => setCat(v)}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition",
                on
                  ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-medium text-[var(--c-brand-hover)]"
                  : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)]",
              )}
            >
              {meta && <span className="size-[7px] rounded-full" style={{ background: meta.dot }} />}
              {label}<span className="tabular-nums text-[11px] opacity-75">{catCount[v] ?? 0}</span>
            </button>
          )
        })}
        <span className="mx-1 h-4 w-px bg-[var(--c-border)]" />
        <button
          type="button"
          onClick={() => setCat("locations")}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition",
            cat === "locations"
              ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-medium text-[var(--c-brand-hover)]"
              : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)]",
          )}
        >
          <Globe2 size={12} /> 地点层级树
        </button>
        <button
          type="button"
          onClick={() => setCat("overrides")}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full border border-dashed px-3 py-1 text-xs transition",
            cat === "overrides"
              ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-medium text-[var(--c-brand-hover)]"
              : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)]",
          )}
        >
          我的修正<span className="tabular-nums text-[11px] opacity-75">{overrides.length}</span>
        </button>
      </div>

      {/* 地点层级树视图 */}
      {cat === "locations" ? (
        <div className="h-[calc(100vh-230px)] min-h-[520px] rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)]">
          <WorldLocationsPanel embedded />
        </div>
      ) : cat === "overrides" ? (
        <MyEditsPanel
          overrides={overrides}
          loadFailed={overridesFailed}
          onUndo={undoOverride}
          onOpenEntity={openEntityByName}
        />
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
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-2.5">
                    {g.list.map((e) => <EntryCard key={e.name} e={e} featured active={activeEntityName === e.name} onOpen={() => openEntityCard(e.name, e.type as EntityType)} />)}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 档案库 */}
          <div>
            <div className="mb-2.5 flex items-baseline gap-2.5">
              <h2 className="font-display text-[17px] font-semibold text-[var(--c-text)]">
                {cat === "all" ? (featuredGroups.length > 0 ? "其余条目" : "全书档案") : CAT_LABEL(cat)}
              </h2>
              <span className="h-px flex-1 bg-[var(--c-border)] opacity-70" />
              <span className="text-[11px] tabular-nums text-[var(--c-text-mute)]">
                {sort === "name" ? "按名称首字分组" : `${sorted.length} 条`}
              </span>
            </div>
            {sorted.length === 0 ? (
              <p className="py-6 text-sm text-[var(--c-text-mute)]">没有匹配的条目</p>
            ) : layout === "table" && sort !== "name" ? (
              <div className="overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[11px] font-semibold text-[var(--c-text-mute)]">
                      <th className="w-40 px-4 py-2.5">词条名称</th>
                      <th className="w-24 px-3 py-2.5">类型</th>
                      <th className="w-28 px-3 py-2.5">出场跨度</th>
                      <th className="px-3 py-2.5">结构化属性与概要</th>
                      <th className="w-20 px-4 py-2.5 text-right">详情</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sorted.map((e) => {
                      const meta = CAT_META[e.type]
                      const parsed = parseDefinitionFields(e.definition)
                      const isSel = activeEntityName === e.name
                      const first = e.first_chapter > 0 ? `第${e.first_chapter}章` : "设定"
                      const last = e.last_chapter ?? e.first_chapter
                      const span = e.first_chapter > 0 && last > e.first_chapter ? `${first}–${last}章` : first
                      return (
                        <tr
                          key={e.name}
                          onClick={() => openEntityCard(e.name, e.type as EntityType)}
                          className={cn(
                            "group cursor-pointer border-b border-[var(--c-border)]/70 transition-colors last:border-none hover:bg-[var(--c-surface-soft)]",
                            isSel && "bg-[var(--c-brand-faint)]/60",
                          )}
                        >
                          <td className="px-4 py-2.5 align-top font-display text-[13.5px] font-semibold text-[var(--c-text)]">
                            {e.name}
                          </td>
                          <td className="px-3 py-2.5 align-top">
                            <span className={cn("inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium", meta?.badge ?? "bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]")}>
                              <span className="size-1.5 rounded-full" style={{ background: meta?.dot ?? "#8c8274" }} />
                              {meta?.label ?? e.type}
                            </span>
                          </td>
                          <td className="px-3 py-2.5 align-top text-[11.5px] tabular-nums text-[var(--c-text-mute)]">
                            <div>{span}</div>
                            {(e.chapter_count ?? 0) > 0 && <div className="text-[11px]">出现 {e.chapter_count} 章</div>}
                          </td>
                          <td className="px-3 py-2.5 align-top">
                            {parsed.length > 0 ? (
                              <div className="flex flex-wrap gap-1.5">
                                {parsed.slice(0, 3).map((pf) => (
                                  <span
                                    key={pf.label}
                                    className="inline-flex max-w-[320px] items-baseline gap-1 rounded border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 py-0.5 text-[11.5px]"
                                  >
                                    <b className="shrink-0 font-semibold text-[var(--c-text-mute)]">{pf.label}</b>
                                    <span className="truncate text-[var(--c-text-soft)]">{pf.value}</span>
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <p className="line-clamp-2 text-[12px] leading-relaxed text-[var(--c-text-soft)]">
                                {e.definition || "暂无补充描述"}
                              </p>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-right align-top">
                            <span className="inline-block rounded border border-transparent px-2 py-0.5 text-[11px] text-[var(--c-text-mute)] transition group-hover:border-[var(--c-border)] group-hover:bg-[var(--c-surface)] group-hover:text-[var(--c-brand-hover)]">
                              侧览 &rsaquo;
                            </span>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            ) : sort === "name" ? (
              <div>
                {nameGroups.map((g) => (
                  <div key={g.ch} className="grid grid-cols-[40px_1fr] gap-3">
                    <div className="sticky top-0 h-fit py-2 text-center font-display text-[16px] font-semibold text-[var(--c-text-mute)]">{g.ch}</div>
                    <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-2 py-2">
                      {g.items.map((e) => <EntryCard key={e.name} e={e} active={activeEntityName === e.name} onOpen={() => openEntityCard(e.name, e.type as EntityType)} />)}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-2 pt-1">
                {sorted.map((e) => <EntryCard key={e.name} e={e} active={activeEntityName === e.name} onOpen={() => openEntityCard(e.name, e.type as EntityType)} />)}
              </div>
            )}
          </div>
        </>
      )}

      {/* 详情 Side Peek 侧抽屉 */}
      {novelId && <EntityCardDrawer novelId={novelId} />}
    </div>
  )
}

function CAT_LABEL(cat: string): string {
  return ({ person: "人物", location: "地点", item: "物品", org: "组织", concept: "概念" } as Record<string, string>)[cat] ?? cat
}

// ─── 词条卡片 ───────────────────────────────────────────────────────────────
function EntryCard({ e, featured, active, onOpen }: {
  e: Entry
  featured?: boolean
  active?: boolean
  onOpen: () => void
}) {
  const meta = CAT_META[e.type]
  const count = e.chapter_count ?? 0
  const last = e.last_chapter ?? e.first_chapter
  const parsed = parseDefinitionFields(e.definition)
  if (featured) {
    return (
      <button
        type="button"
        onClick={onOpen}
        className={cn(
          "rounded-[10px] border bg-[var(--c-surface)] p-3 text-left transition hover:-translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--c-brand)]/35",
          active ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)]/40" : "border-[var(--c-border)] hover:border-[var(--c-border-strong)]",
        )}
      >
        <span className="flex items-center gap-2">
          <span className="size-2 rounded-full" style={{ background: meta?.dot ?? "#8c8274" }} />
          <span className="min-w-0 flex-1 truncate font-display text-[15px] font-semibold text-[var(--c-text)]">{e.name}</span>
          <span className="rounded-full bg-[var(--c-brand-faint)] px-2 py-px text-[11px] font-medium text-[var(--c-brand-hover)]">主要</span>
          <span className="shrink-0 rounded-full bg-[var(--c-surface-soft)] px-2 py-px text-[11px] text-[var(--c-text-soft)]">{meta?.label ?? e.type}</span>
        </span>
        <span className="mt-1.5 block truncate text-xs text-[var(--c-text-soft)]">
          {parsed.length > 0 ? parsed.map((pf) => `${pf.label}：${pf.value}`).slice(0, 2).join(" · ") : (e.definition || "暂无描述")}
        </span>
        <span className="mt-2 flex gap-3 text-[11px] tabular-nums text-[var(--c-text-mute)]">
          <span>出场 <b className="font-medium text-[var(--c-text)]">{count}</b> 章</span>
          <span>首现 <b className="font-medium text-[var(--c-text)]">{e.first_chapter > 0 ? `第${e.first_chapter}章` : "设定"}</b></span>
          <span>最近 <b className="font-medium text-[var(--c-text)]">第{last}章</b></span>
        </span>
      </button>
    )
  }
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cn(
        "rounded-lg border bg-[var(--c-surface)] p-2.5 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--c-brand)]/35",
        active ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)]/40" : "border-[var(--c-border)] hover:border-[var(--c-brand)]",
      )}
    >
      <span className="flex items-center gap-2">
        <span className="size-[7px] shrink-0 rounded-full" style={{ background: meta?.dot ?? "#8c8274" }} />
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--c-text)]">{e.name}</span>
        <span className="shrink-0 rounded-full bg-[var(--c-surface-soft)] px-2 py-px text-[11px] text-[var(--c-text-soft)]">{meta?.label ?? e.type}</span>
      </span>
      <span className="mt-1.5 block truncate text-[11.5px] text-[var(--c-text-soft)]">
        {parsed.length > 0 ? parsed.map((pf) => `${pf.label}：${pf.value}`).slice(0, 2).join(" · ") : (e.definition || "暂无描述")}
      </span>
      <span className="mt-1.5 flex gap-2.5 text-[11px] text-stone-400">
        <span>{e.first_chapter > 0 ? `首现 第${e.first_chapter}章` : "设定条目"}</span>
        <span>{count > 0 ? `出场 ${count} 章` : "正文未出现"}</span>
      </span>
    </button>
  )
}

// 「我的修正」列表见 components/shared/MyEditsPanel —— 2026-09-15，
// 本页原有的只读 OverridesList 被它取代（它多一条逐条撤销的能力）。
