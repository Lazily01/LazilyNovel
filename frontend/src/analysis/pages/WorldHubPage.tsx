import { useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import {
  ChevronDown,
  ChevronRight,
  Globe2,
  Loader2,
  Map as MapIcon,
  Search,
} from "lucide-react"
import { WarmSelect } from "../components/shared/WarmSelect"
import {
  fetchEncyclopediaEntries,
  fetchMapData,
} from "../api/client"
import type {
  MapData,
  MapLocation,
} from "../api/types"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useEntityCardStore } from "../stores/entityCardStore"
import { EntityCardDrawer } from "../components/entity-cards/EntityCardDrawer"
import { cn } from "../lib/utils"

/**
 * 世界工作台（v2.1，列表版）。
 *
 * 左：地点层级树 + 层级分类筛选（chips 过滤树与列表）
 * 中：地点列表（表格：名称/层级/上级/提及）
 * 右：选中地点详情，只回答两个问题——
 *     ① 这个地方的情况（层级/所属/百科）
 *     ② 这里发生过什么（geography_context：location 类=地点描写、spatial 类=空间描写）
 *
 * 2026-09-21：geo/地图链随 ADR-0002 归档（引擎 8.7k + 前端 5.9k 行），
 * 地图/轨迹/图层/编辑拖拽/导出/质检视图整体下线，本页只保留列表与详情；
 * 数据改由轻量端点供数（同一 URL，响应里地图字段为空壳）。
 * 找回路径：archive/geo-map-2026-09-21/（git mv 归档，非删除）。
 */

type EntryLite = { name: string; type: string; definition: string; first_chapter: number; chapter_count?: number }
type EventItem = { chapter: number; text: string }

// 地名层级中文名。原在已归档的 worldStructureEditor/constants.ts，此处内联 —— 本页是唯一消费者。
const TIER_LABELS: Record<string, string> = {
  continent: "大洲", region: "区域", province: "省/路", prefecture: "州/府",
  city: "城市", town: "城镇", village: "村庄", landmark: "地标",
  building: "建筑", room: "房间", invalid: "无效地点",
}

// TIER_LABELS 缺失的兜底（world_structure 的 tier 枚举更宽）
const TIER_FALLBACK: Record<string, string> = {
  world: "世界",
  kingdom: "国",
  site: "地点",
}
const tierLabel = (t: string) => TIER_LABELS[t] ?? TIER_FALLBACK[t] ?? t

export function WorldLocationsPanel({ embedded = false }: { embedded?: boolean }) {
  const { novelId } = useParams<{ novelId: string }>()
  const {
    chapterStart, chapterEnd,
    setRange, setAnalyzedRange, resetForNovel,
  } = useChapterRangeStore()

  const [mapData, setMapData] = useState<MapData | null>(null)
  const [entries, setEntries] = useState<EntryLite[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  /** 换章节时的软加载：旧数据保持显示，仅角落转圈 */
  const [mapRefreshing, setMapRefreshing] = useState(false)
  const [search, setSearch] = useState("")
  const [tierFilter, setTierFilter] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  /** 首屏加载文案分两段：超 800ms 才切第二段，避免一闪而过 */
  const [loadStage, setLoadStage] = useState<"fetch" | "aggregate">("fetch")

  const openEntityCard = useEntityCardStore((s) => s.openCard)

  // 跨章节保留地点信息：换范围后选中的地点若不在新范围，详情仍可显示
  const allLocsRef = useRef<Map<string, MapLocation>>(new Map())
  // 已加载的 [起,止] 范围（首屏无参全量加载后记录 analyzed_range，防吸附重复请求）
  const lastRangeRef = useRef<{ s: number; e: number } | null>(null)

  // ── 取数：只依赖 [书, 章节]，失败不影响其余面板 ──
  useEffect(() => {
    if (!novelId) return
    const hasExplicit = !(chapterStart <= 1 && chapterEnd <= 1)
    if (hasExplicit && lastRangeRef.current
      && lastRangeRef.current.s === chapterStart && lastRangeRef.current.e === chapterEnd) {
      return // 这个范围已经加载过
    }
    let cancelled = false
    setMapRefreshing(true)
    const req = hasExplicit
      ? fetchMapData(novelId, chapterStart, chapterEnd)
      : fetchMapData(novelId)
    req.then((data) => {
      if (cancelled) return
      setMapData(data)
      allLocsRef.current = new Map([
        ...allLocsRef.current,
        ...data.locations.map((l) => [l.name, l] as const),
      ])
      if (data.analyzed_range && data.analyzed_range[0] > 0) {
        setAnalyzedRange(data.analyzed_range[0], data.analyzed_range[1])
        lastRangeRef.current = hasExplicit
          ? { s: chapterStart, e: chapterEnd }
          : { s: data.analyzed_range[0], e: data.analyzed_range[1] }
      }
      // 只在首次初始化树展开状态
      setExpanded((prev) => {
        if (prev.size > 0) return prev
        const nameSet = new Set(data.locations.map((l) => l.name))
        return new Set(
          data.locations
            .filter((l) => !l.parent || !nameSet.has(l.parent))
            .map((l) => l.name),
        )
      })
      if (data.locations.length > 0) {
        setSelected((prev) => prev ?? data.locations[0].name)
      }
      setInitialLoading(false)
      setMapRefreshing(false)
    }).catch(() => {
      if (cancelled) return
      setInitialError((prev) => prev ?? "地点数据加载失败")
      setInitialLoading(false)
      setMapRefreshing(false)
    })
    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd, setAnalyzedRange])

  // ── 百科条目：按书取一次 ──
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    fetchEncyclopediaEntries(novelId)
      .then((res) => { if (!cancelled) setEntries(res.entries) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [novelId])

  useEffect(() => { resetForNovel(novelId ?? "") }, [novelId, resetForNovel])

  // 首屏加载文案：超 800ms 才切第二段（快加载时不该闪一下）
  useEffect(() => {
    if (!initialLoading) return
    setLoadStage("fetch")
    const t = setTimeout(() => setLoadStage("aggregate"), 800)
    return () => clearTimeout(t)
  }, [initialLoading])

  const locs = mapData?.locations ?? []

  const byName = useMemo(() => new Map(locs.map((l) => [l.name, l])), [locs])

  /** parent → children（parent 缺失/悬空的记为根） */
  const childrenOf = useMemo(() => {
    const m = new Map<string, MapLocation[]>()
    for (const l of locs) {
      const key = l.parent && byName.has(l.parent) ? l.parent : "__root__"
      if (!m.has(key)) m.set(key, [])
      m.get(key)!.push(l)
    }
    for (const list of m.values()) {
      list.sort((a, b) => a.level - b.level || b.mention_count - a.mention_count)
    }
    return m
  }, [locs, byName])

  const roots = childrenOf.get("__root__") ?? []

  /** 数据里实际出现的层级 → 分类 chips（按行政粒度排序） */
  const tierChips = useMemo(() => {
    const present = new Set(locs.map((l) => l.tier).filter(Boolean) as string[])
    const ordered = ["continent", "kingdom", "region", "city", "town", "village", "landmark", "building", "room"]
    const hits = ordered.filter((t) => present.has(t))
    for (const t of present) if (!ordered.includes(t)) hits.push(t)
    return hits
  }, [locs])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q && !tierFilter) return null
    return locs.filter((l) => {
      if (tierFilter && (l.tier ?? "") !== tierFilter) return false
      if (q && !l.name.toLowerCase().includes(q)) return false
      return true
    })
  }, [locs, search, tierFilter])

  const selectedLoc = selected ? byName.get(selected) ?? allLocsRef.current.get(selected) ?? null : null
  const selectedEntry = selected ? entries.find((e) => e.name === selected) ?? null : null
  const selectedChildren = selected ? childrenOf.get(selected) ?? [] : []

  /** 这里发生过什么：geography_context 按章给该地点的事件文本 */
  const selectedEvents = useMemo<EventItem[]>(() => {
    if (!selected || !mapData?.geography_context) return []
    const out: EventItem[] = []
    for (const gc of mapData.geography_context) {
      for (const e of gc.entries) {
        if (e.type === "location" && e.name === selected && e.text.trim()) {
          out.push({ chapter: gc.chapter, text: e.text.trim() })
        }
      }
    }
    return out.sort((a, b) => a.chapter - b.chapter)
  }, [mapData, selected])

  /**
   * 与该地点相关的空间关系叙述。
   * geography_context 的另一半（type=spatial），name 形如「源 → 目标」，
   * text 是原文里支撑这条空间关系的叙述证据。
   */
  const selectedSpatial = useMemo<EventItem[]>(() => {
    if (!selected || !mapData?.geography_context) return []
    const out: EventItem[] = []
    for (const gc of mapData.geography_context) {
      for (const e of gc.entries) {
        if (e.type !== "spatial" || !e.text.trim()) continue
        const [src, tgt] = e.name.split(" → ")
        if (src === selected || tgt === selected) {
          out.push({ chapter: gc.chapter, text: `${e.name}｜${e.text.trim()}` })
        }
      }
    }
    return out.sort((a, b) => a.chapter - b.chapter)
  }, [mapData, selected])

  const toggle = (name: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name); else next.add(name)
      return next
    })
  }

  if (initialLoading) {
    return (
      <div
        className="flex h-64 flex-col items-center justify-center gap-2.5 text-stone-400"
        role="status"
        aria-live="polite"
      >
        <Loader2 className="animate-spin" />
        <p className="text-sm">
          {loadStage === "fetch" ? "加载地点数据…" : "聚合地点描写…"}
        </p>
      </div>
    )
  }
  if (initialError || !mapData) {
    return (
      <div className="flex h-64 flex-col items-center justify-center gap-1.5 text-sm text-stone-400">
        <p>{initialError ?? "暂无数据"}</p>
        <p className="text-[11px]">完成章节分析后，地点与描写会在这里生成</p>
      </div>
    )
  }

  const rangeLabel = `${chapterStart}–${chapterEnd} 章`

  return (
    <div className="flex h-full min-h-[520px] flex-col gap-3 p-3">
      {/* 头部：地点概览 + 章节范围下拉 + 搜索 */}
      <header className="flex shrink-0 flex-wrap items-center gap-3">
        <div className="inline-flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--c-text)]">
          <Globe2 size={13} className="text-[var(--c-brand)]" />
          <span>地点层级</span>
          <span className="tabular-nums text-[var(--c-text-mute)] font-normal">{locs.length} 处</span>
        </div>

        <div className="flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1">
          <ChapterSelect value={chapterStart} onChange={(v) => setRange(v, Math.max(v, chapterEnd))} label="从" />
          <span className="text-[11px] text-[var(--c-text-mute)]">到</span>
          <ChapterSelect value={chapterEnd} onChange={(v) => setRange(Math.min(v, chapterStart), v)} />
        </div>

        <label className="ml-auto flex w-52 items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 focus-within:ring-2 focus-within:ring-emerald-600/30">
          <Search size={13} className="shrink-0 text-stone-400" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索地点…"
            aria-label="搜索地点"
            className="w-full bg-transparent text-xs text-stone-800 outline-none placeholder:text-stone-400"
          />
        </label>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-[240px_minmax(0,1fr)_300px] gap-3">
        {/* ═══ 左：层级树 ═══ */}
        <nav className="wb-card flex min-h-0 flex-col overflow-hidden" aria-label="地点层级树">
          <p className="wb-flabel shrink-0 px-2 pb-1.5">层级树</p>
          {tierChips.length > 0 && (
            <div className="flex shrink-0 flex-wrap gap-1.5 px-2 pb-2">
              <button
                onClick={() => setTierFilter(null)}
                className={cn(
                  "rounded-full border px-2 py-0.5 text-[11px] transition",
                  tierFilter === null
                    ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700"
                    : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]",
                )}
              >
                全部
              </button>
              {tierChips.map((t) => (
                <button
                  key={t}
                  onClick={() => setTierFilter(tierFilter === t ? null : t)}
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-[11px] transition",
                    tierFilter === t
                      ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700"
                      : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]",
                  )}
                >
                  {tierLabel(t)}
                </button>
              ))}
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {locs.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 px-3 text-center">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-stone-100">
                  <MapIcon size={18} strokeWidth={1.5} className="text-stone-300" />
                </div>
                <p className="text-xs text-stone-500">
                  {rangeLabel}内没有地点记录，换个章节范围或先完成章节分析。
                </p>
              </div>
            ) : filtered ? (
              filtered.length === 0 ? (
                <p className="px-2 py-3 text-xs text-stone-400">没有匹配的地点</p>
              ) : (
                filtered.map((l) => (
                  <TreeRow key={l.name} loc={l} depth={0} hasChildren={false} isOpen={false} selected={selected === l.name} onSelect={setSelected} onToggle={() => {}} />
                ))
              )
            ) : (
              roots.map((l) => (
                <TreeNode
                  key={l.name}
                  loc={l}
                  depth={0}
                  childrenOf={childrenOf}
                  expanded={expanded}
                  onToggle={toggle}
                  selected={selected}
                  onSelect={setSelected}
                />
              ))
            )}
          </div>
        </nav>

        {/* ═══ 中：地点列表 ═══ */}
        <main className="wb-card relative min-h-0 overflow-hidden">
          {mapRefreshing && (
            <div
              className="absolute right-3 top-3 z-10 flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1 text-[11px] text-stone-500 shadow-sm"
              role="status"
            >
              <Loader2 size={11} className="animate-spin" />
              {rangeLabel}加载中…
            </div>
          )}
          <div className="h-full overflow-y-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="sticky top-0 bg-[var(--c-surface)] text-[11px] text-stone-400">
                <tr className="border-b border-[var(--c-border)]">
                  <th className="px-4 py-2 font-medium">名称</th>
                  <th className="px-3 py-2 font-medium">层级</th>
                  <th className="px-3 py-2 font-medium">上级</th>
                  <th className="px-3 py-2 text-right font-medium">提及</th>
                </tr>
              </thead>
              <tbody>
                {(filtered ?? [...locs].sort((a, b) => b.mention_count - a.mention_count)).map((l) => (
                  <tr
                    key={l.name}
                    onClick={() => setSelected(l.name)}
                    className={cn(
                      "cursor-pointer border-b border-[var(--c-border)]/60 transition hover:bg-[var(--c-surface-soft)]",
                      selected === l.name && "bg-[var(--c-brand-faint)]",
                    )}
                  >
                    <td className="px-4 py-2 font-medium text-stone-800">{l.name}</td>
                    <td className="px-3 py-2 text-stone-500">{tierLabel(l.tier ?? l.type)}</td>
                    <td className="px-3 py-2 text-stone-500">{l.parent ?? "—"}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-stone-500">{l.mention_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </main>

        {/* ═══ 右：详情面板（情况 + 发生过的事） ═══ */}
        <aside className="wb-card wb-card--scroll min-h-0 px-4 py-3.5" aria-label="地点详情">
          {selectedLoc ? (
            <>
              <div className="flex items-center gap-2">
                <h2 className="font-display text-[17px] font-bold text-stone-900">{selectedLoc.name}</h2>
                {(selectedLoc.tier || selectedLoc.type) && (
                  <span className="rounded-full bg-[var(--c-brand-faint)] px-2 py-0.5 text-[11px] text-emerald-700">
                    {tierLabel(selectedLoc.tier ?? selectedLoc.type)}
                  </span>
                )}
                <button
                  onClick={() => openEntityCard(selectedLoc.name, "location")}
                  className="ml-auto shrink-0 whitespace-nowrap rounded-md border border-[var(--c-border)] px-2 py-0.5 text-[11px] text-stone-500 transition hover:border-[var(--c-brand)] hover:text-emerald-700"
                >
                  打开档案
                </button>
              </div>

              {/* ① 地点情况 */}
              <div className="mt-3 space-y-1.5 text-xs leading-relaxed">
                {selectedLoc.parent && (
                  <p className="flex gap-2">
                    <span className="w-8 shrink-0 text-stone-400">所属</span>
                    <button className="text-emerald-700 hover:underline" onClick={() => setSelected(selectedLoc.parent!)}>{selectedLoc.parent}</button>
                  </p>
                )}
                <p className="flex gap-2">
                  <span className="w-8 shrink-0 text-stone-400">提及</span>
                  <span className="tabular-nums text-stone-600">{selectedLoc.mention_count} 次 · {rangeLabel}</span>
                </p>
              </div>
              {selectedEntry?.definition && (
                <p className="mt-2 text-xs leading-relaxed text-stone-600">{selectedEntry.definition}</p>
              )}

              {/* ② 这里发生过的事 */}
              <p className="wb-flabel mt-4">这里发生过的事</p>
              {selectedEvents.length === 0 ? (
                <p className="mt-1 text-xs text-stone-400">
                  {rangeLabel}内这里没有情节记录，换个章节范围看看。
                </p>
              ) : (
                <ol className="mt-1.5 space-y-2">
                  {selectedEvents.slice(0, 10).map((ev, i) => (
                    <li key={i} className="flex gap-2 border-b border-dashed border-[var(--c-border)]/70 pb-2 text-xs leading-relaxed last:border-none">
                      <span className="shrink-0 font-semibold text-emerald-700">第{ev.chapter}章</span>
                      <span className="text-stone-600">{ev.text}</span>
                    </li>
                  ))}
                </ol>
              )}
              {selectedEvents.length > 10 && (
                <p className="mt-1.5 text-[11px] text-stone-400">还有 {selectedEvents.length - 10} 条，缩小章节范围查看更多。</p>
              )}

              {/* ②' 与这里相关的空间描写（原文叙述证据）*/}
              {selectedSpatial.length > 0 && (
                <>
                  <p className="wb-flabel mt-4">空间描写</p>
                  <ol className="mt-1.5 space-y-2">
                    {selectedSpatial.slice(0, 8).map((ev, i) => (
                      <li
                        key={i}
                        className="flex gap-2 border-b border-dashed border-[var(--c-border)]/70 pb-2 text-xs leading-relaxed last:border-none"
                      >
                        <span className="shrink-0 font-semibold text-amber-700">第{ev.chapter}章</span>
                        <span className="text-stone-600">{ev.text}</span>
                      </li>
                    ))}
                  </ol>
                  {selectedSpatial.length > 8 && (
                    <p className="mt-1.5 text-[11px] text-stone-400">还有 {selectedSpatial.length - 8} 条。</p>
                  )}
                </>
              )}

              {/* 子地点 */}
              {selectedChildren.length > 0 && (
                <>
                  <p className="wb-flabel mt-4">下辖地点</p>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {selectedChildren.map((c) => (
                      <button
                        key={c.name}
                        onClick={() => setSelected(c.name)}
                        className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-0.5 text-[11px] text-stone-600 transition hover:border-[var(--c-brand)] hover:text-emerald-700"
                      >
                        {c.name}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </>
          ) : (
            <p className="text-xs leading-relaxed text-stone-400">
              在列表或层级树中选择一个地点，这里会显示它的情况与发生过的事。
            </p>
          )}
        </aside>
      </div>

      {/* 实体卡片 */}
      {!embedded && novelId && <EntityCardDrawer novelId={novelId} />}
    </div>
  )
}

export default function WorldHubPage() {
  return <WorldLocationsPanel />
}

// ─── 章节范围下拉（自定义暖纸 Select，替代原生 select） ─────────────────────
function ChapterSelect({ value, onChange, label }: {
  value: number
  onChange: (v: number) => void
  label?: string
}) {
  const max = useChapterRangeStore((s) => s.analyzedLast) || 1
  const current = Math.min(value, max)
  const options = Array.from({ length: max }, (_, i) => ({
    value: String(i + 1),
    label: `第 ${i + 1} 章`,
  }))
  return (
    <div className="flex items-center gap-1.5">
      {label && <span className="text-[11px] text-[var(--c-text-mute)]">{label}</span>}
      <WarmSelect
        value={String(current)}
        onValueChange={(v) => onChange(Number(v))}
        ariaLabel={`${label || "章节"}选择`}
        className="h-7 min-w-[84px]"
        options={options}
      />
    </div>
  )
}

// ─── 层级树节点 ─────────────────────────────────────────────────────────────
// 交互约定：点击行 = 选中该地点；有子级时同时展开/收起。
function TreeRow({ loc, depth, hasChildren, isOpen, selected, onSelect, onToggle }: {
  loc: MapLocation
  depth: number
  hasChildren: boolean
  isOpen: boolean
  selected: boolean
  onSelect: (name: string) => void
  onToggle: () => void
}) {
  return (
    <button
      onClick={() => { onSelect(loc.name); if (hasChildren) onToggle() }}
      className={cn(
        "flex w-full items-center gap-1 rounded-md py-1 pr-2 text-left text-xs transition hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30",
        selected && "bg-[var(--c-brand-faint)] font-semibold text-emerald-700",
      )}
      style={{ paddingLeft: 6 + depth * 14 }}
    >
      <span className="flex w-3.5 shrink-0 justify-center text-stone-400">
        {hasChildren && (isOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />)}
      </span>
      <span className={cn("min-w-0 flex-1 truncate", selected ? "text-emerald-700" : "text-stone-800")}>{loc.name}</span>
      {loc.tier && (
        <span className="shrink-0 text-[11px] text-stone-400">{tierLabel(loc.tier)}</span>
      )}
    </button>
  )
}

function TreeNode({ loc, depth, childrenOf, expanded, onToggle, selected, onSelect }: {
  loc: MapLocation
  depth: number
  childrenOf: Map<string, MapLocation[]>
  expanded: Set<string>
  onToggle: (name: string) => void
  selected: string | null
  onSelect: (name: string) => void
}) {
  const children = childrenOf.get(loc.name) ?? []
  const isOpen = expanded.has(loc.name)
  return (
    <>
      <TreeRow
        loc={loc}
        depth={depth}
        hasChildren={children.length > 0}
        isOpen={isOpen}
        selected={selected === loc.name}
        onSelect={onSelect}
        onToggle={() => onToggle(loc.name)}
      />
      {isOpen && children.map((c) => (
        <TreeNode
          key={c.name}
          loc={c}
          depth={depth + 1}
          childrenOf={childrenOf}
          expanded={expanded}
          onToggle={onToggle}
          selected={selected}
          onSelect={onSelect}
        />
      ))}
    </>
  )
}
