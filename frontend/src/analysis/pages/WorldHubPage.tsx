import { useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import {
  ChevronDown,
  ChevronRight,
  Loader2,
  Map as MapIcon,
  Network,
  Rows3,
  Search,
} from "lucide-react"
import { fetchEncyclopediaEntries, fetchMapData } from "../api/client"
import type { MapData, MapLocation } from "../api/types"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { NovelMap } from "../components/visualization/NovelMap"
import { TIER_LABELS } from "../components/visualization/worldStructureEditor/constants"
import { mapDecor } from "../lib/mapDecor"
import { cn } from "../lib/utils"

/**
 * 世界工作台（v2）。
 *
 * 左：地点层级树 + 层级分类筛选（chips 过滤树与列表）
 * 中：地图（复用 NovelMap）/ 列表 两视图 + 章节范围下拉（同一张地图，
 *     章节是过滤器，不做 N 张并列章节地图）
 * 右：选中地点详情，只回答两个问题——
 *     ① 这个地方的情况（层级/所属/百科）
 *     ② 这里发生过什么（geography_context 按章给事件文本）
 *
 * 取数纪律（2026-09-13 性能修复）：
 * - 百科条目按书取一次，不随章节范围重拉；
 * - 地图按 [书, 章节] 单独取，换范围时旧图保持显示（stale-while-revalidate），
 *   只在地图角落转小圈，绝不整页重挂载；
 * - 同一 [起,止] 范围去重：首屏「无参全量 → store 吸附」不触发第二次请求。
 *
 * 待接：编辑模式（override 沙盒）、诊断抽屉、人物轨迹面板。
 */
type ViewMode = "map" | "list"

type EntryLite = { name: string; type: string; definition: string; first_chapter: number; chapter_count?: number }
type EventItem = { chapter: number; text: string }

// TIER_LABELS 缺失的兜底（world_structure 的 tier 枚举更宽）
const TIER_FALLBACK: Record<string, string> = {
  world: "世界",
  kingdom: "国",
  site: "地点",
}
const tierLabel = (t: string) => TIER_LABELS[t] ?? TIER_FALLBACK[t] ?? t

export default function WorldHubPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const {
    chapterStart, chapterEnd,
    analyzedFirst, analyzedLast,
    setRange, setAnalyzedRange, resetForNovel,
  } = useChapterRangeStore()

  const [mapData, setMapData] = useState<MapData | null>(null)
  const [entries, setEntries] = useState<EntryLite[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  /** 换章节时的软加载：旧图保持显示，仅地图角落转圈 */
  const [mapRefreshing, setMapRefreshing] = useState(false)
  const [view, setView] = useState<ViewMode>("map")
  const [search, setSearch] = useState("")
  const [tierFilter, setTierFilter] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  // 跨章节保留地点信息：换范围后选中的地点若不在新范围，详情仍可显示
  const allLocsRef = useRef<Map<string, MapLocation>>(new Map())
  // 已加载的 [起,止] 范围（首屏无参全量加载后记录 analyzed_range，防吸附重复请求）
  const lastRangeRef = useRef<{ s: number; e: number } | null>(null)

  // ── 地图取数：只依赖 [书, 章节]，失败不影响其余面板 ──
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
      : fetchMapData(novelId) // 首屏：无参 = 全部分析范围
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
      setInitialLoading(false)
      setMapRefreshing(false)
    }).catch(() => {
      if (cancelled) return
      setInitialError((prev) => prev ?? "地图数据加载失败")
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

  const toggle = (name: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name); else next.add(name)
      return next
    })
  }

  if (initialLoading) {
    return <div className="flex h-64 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }
  if (initialError || !mapData) {
    return <div className="flex h-64 items-center justify-center text-sm text-stone-400">{initialError ?? "暂无数据"}</div>
  }

  const rangeLabel = `${chapterStart}–${chapterEnd} 章`
  // 地图名：最顶层地点（如「城里」），没有则用层名或泛称
  const mapTitle = roots[0]?.name
    ? `${roots[0].name}舆图`
    : mapData?.world_structure?.layers?.[0]?.name
      ? `${mapData.world_structure.layers[0].name}舆图`
      : "世界舆图"

  return (
    <div className="flex h-[calc(100vh-130px)] min-h-[520px] flex-col gap-3 p-3">
      {/* 头部：视图切换 + 章节范围下拉 + 搜索 */}
      <header className="flex shrink-0 flex-wrap items-center gap-3">
        <div className="wb-tabs" role="tablist" aria-label="工作台视图">
          <button role="tab" aria-selected={view === "map"} className={cn("wb-tab", view === "map" && "on")} onClick={() => setView("map")}>
            <MapIcon size={12} /> 地图
          </button>
          <button role="tab" aria-selected={view === "list"} className={cn("wb-tab", view === "list" && "on")} onClick={() => setView("list")}>
            <Rows3 size={12} /> 列表
          </button>
          <button role="tab" aria-selected={false} className="wb-tab" disabled title="关系图视图下一步接入">
            <Network size={12} /> 关系图
          </button>
        </div>

        <div className="flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5">
          <ChapterSelect value={chapterStart} onChange={(v) => setRange(v, Math.max(v, chapterEnd))} label="从" />
          <span className="text-[11px] text-stone-400">到</span>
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
          {/* 层级分类 chips */}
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
            {filtered ? (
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

        {/* ═══ 中：主视图 ═══ */}
        <main className="wb-card relative min-h-0 overflow-hidden">
          {view === "map" ? (
            <div className="relative h-full w-full">
              <NovelMap
                locations={mapData.locations}
                layout={mapData.layout}
                allLocations={mapData.locations}
                allLayout={mapData.layout}
                layoutMode={mapData.layout_mode}
                terrainUrl={mapData.terrain_url}
                decor={mapDecor(mapData)}
                visibleLocationNames={new Set(mapData.layout.map((li) => li.name))}
                portals={mapData.portals}
                canvasSize={mapData.canvas_size}
                spatialScale={mapData.spatial_scale}
                onLocationClick={(name) => setSelected(name)}
              />
              {/* 地图名 + 章节范围（左上） */}
              <div className="pointer-events-none absolute left-4 top-3 select-none">
                <p className="font-display text-[15px] font-semibold" style={{ color: "rgba(82,77,63,0.85)" }}>
                  {mapTitle}
                </p>
                <p className="text-[11px]" style={{ color: "rgba(120,110,90,0.7)" }}>
                  {rangeLabel} · {locs.length} 处地点
                </p>
              </div>
              {/* 舆图式内边框 */}
              <div
                className="pointer-events-none absolute inset-2.5 rounded-md border"
                style={{ borderColor: "rgba(139,115,85,0.30)" }}
                aria-hidden="true"
              />
              {/* 换章节软加载：旧图保持显示，角落转圈 */}
              {mapRefreshing && (
                <div
                  className="absolute right-3 top-3 flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1 text-[11px] text-stone-500 shadow-sm"
                  role="status"
                >
                  <Loader2 size={11} className="animate-spin" />
                  {rangeLabel}加载中…
                </div>
              )}
            </div>
          ) : (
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
          )}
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
              在地图、列表或层级树中选择一个地点，这里会显示它的情况与发生过的事。
            </p>
          )}
        </aside>
      </div>
    </div>
  )
}

// ─── 章节范围下拉 ───────────────────────────────────────────────────────────
function ChapterSelect({ value, onChange, label }: {
  value: number
  onChange: (v: number) => void
  label?: string
}) {
  const max = useChapterRangeStore((s) => s.analyzedLast) || 1
  const options = Array.from({ length: max }, (_, i) => i + 1)
  return (
    <label className="flex items-center gap-1">
      {label && <span className="text-[11px] text-stone-400">{label}</span>}
      <select
        value={Math.min(value, max)}
        onChange={(e) => onChange(Number(e.target.value))}
        aria-label={`${label || "章节"}选择`}
        className="cursor-pointer rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-1.5 py-1 text-xs text-stone-800 outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
      >
        {options.map((n) => (
          <option key={n} value={n}>第 {n} 章</option>
        ))}
      </select>
    </label>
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
        <span className="shrink-0 text-[10px] text-stone-400">{tierLabel(loc.tier)}</span>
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
