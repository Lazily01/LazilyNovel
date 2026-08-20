import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { useVirtualizer } from "@tanstack/react-virtual"
import { BookOpen } from "lucide-react"
import { fetchEncyclopediaStats, fetchEncyclopediaEntries, fetchConceptDetail, fetchLocationConflicts, fetchWorldStructure, rebuildHierarchy, applyHierarchyChanges, conceptRename, conceptRecategory, conceptDelete } from "@/api/client"
import type { WorldStructureData } from "@/api/types"
import { novelPath } from "@/lib/novelPaths"
import type { HierarchyRebuildResult } from "@/api/types"
import { useEntityCardStore } from "@/stores/entityCardStore"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { MyEditsPanel } from "@/components/shared/MyEditsPanel"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"
import { recordTabVisit } from "@/lib/tabTracking"
import { PlanningSection, usePlanningAssets } from "../lib/planningAssets"

interface CategoryStats {
  total: number
  person: number
  location: number
  item: number
  org: number
  concept: number
  concept_categories: Record<string, number>
}

interface VariantHint {
  canonical: string
  variant_type: "typo" | "char_variant"
  note: string
}

interface EncEntry {
  name: string
  type: string
  category: string
  definition: string
  first_chapter: number
  chapter_count?: number
  parent?: string | null
  depth?: number
  tier?: string
  icon?: string
  variant_hint?: VariantHint
}

interface ConceptDetail {
  name: string
  category: string
  definition: string
  first_chapter: number
  excerpts: { chapter: number; text: string }[]
  related_concepts: string[]
  related_entities: { name: string; type: string; chapter: number }[]
}

const TYPE_COLORS: Record<string, string> = {
  person: "#3b82f6",
  location: "#10b981",
  item: "#f59e0b",
  org: "#8b5cf6",
  concept: "#6b7280",
}

const TYPE_LABELS: Record<string, string> = {
  person: "人物",
  location: "地点",
  item: "物品",
  org: "组织",
  concept: "概念",
}

const TIER_LABELS: Record<string, string> = {
  world: "世界",
  continent: "大陆",
  kingdom: "国",
  region: "区域",
  city: "城",
  site: "场所",
  building: "建筑",
}

const TIER_COLORS: Record<string, string> = {
  world: "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300",
  continent: "bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-300",
  kingdom: "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300",
  region: "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/40 dark:text-yellow-300",
  city: "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300",
  site: "bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300",
  building: "bg-slate-100 text-slate-700 dark:bg-slate-800/40 dark:text-slate-300",
}

export default function EncyclopediaPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const openEntityCard = useEntityCardStore((s) => s.openCard)
  // 规划资产：圣经世界规则（建书时设定）
  const { bible } = usePlanningAssets(novelId)
  const [stats, setStats] = useState<CategoryStats | null>(null)
  const [entries, setEntries] = useState<EncEntry[]>([])
  const [loading, setLoading] = useState(true)

  const [activeCategory, setActiveCategory] = useState<string | null>(null)
  const [sortBy, setSortBy] = useState<"name" | "chapter" | "hierarchy" | "mentions">("name")
  const [search, setSearch] = useState("")
  const [showConceptCats, setShowConceptCats] = useState(false)
  // 章节范围筛选（仅展示该范围内出场过的实体）
  const [chapterStart, setChapterStart] = useState<number | null>(null)
  const [chapterEnd, setChapterEnd] = useState<number | null>(null)
  const [conceptDetail, setConceptDetail] = useState<ConceptDetail | null>(null)
  const [conceptEditMode, setConceptEditMode] = useState<null | "rename" | "recategory">(null)
  const [conceptEditValue, setConceptEditValue] = useState("")
  const [conceptEditBusy, setConceptEditBusy] = useState(false)

  // Esc 关闭概念抽屉（与 EntityCardDrawer 行为统一）
  useEffect(() => {
    if (!conceptDetail) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setConceptDetail(null)
        setConceptEditMode(null)
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [conceptDetail])
  const [refreshKey, setRefreshKey] = useState(0)
  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(new Set())
  const [rebuilding, setRebuilding] = useState(false)
  const [rebuildProgress, setRebuildProgress] = useState("")
  const [toast, setToast] = useState<string | null>(null)
  const [rebuildResult, setRebuildResult] = useState<HierarchyRebuildResult | null>(null)
  const [selectedChanges, setSelectedChanges] = useState<Set<number>>(new Set())
  const [applying, setApplying] = useState(false)
  const [conflictMap, setConflictMap] = useState<Record<string, { type: string; severity: string; description: string; chapters: number[] }[]>>({})
  const [worldStructure, setWorldStructure] = useState<WorldStructureData | null>(null)

  useEffect(() => { recordTabVisit("encyclopedia") }, [])

  // Reset hierarchy sort when leaving location category
  useEffect(() => {
    if (activeCategory !== "location" && sortBy === "hierarchy") setSortBy("name")
    if (activeCategory === "location" && sortBy === "hierarchy") return // keep hierarchy
  }, [activeCategory, sortBy])

  // Load stats
  useEffect(() => {
    if (!novelId) return
    fetchEncyclopediaStats(novelId).then((data) => setStats(data as unknown as CategoryStats))
  }, [novelId, refreshKey])

  // Load location conflicts when hierarchy view is active
  useEffect(() => {
    if (!novelId || sortBy !== "hierarchy") return
    fetchLocationConflicts(novelId).then(setConflictMap)
  }, [novelId, sortBy])

  // Load entries when category or sort changes
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setConceptDetail(null)
    trackEvent("view_encyclopedia")
    fetchEncyclopediaEntries(novelId, activeCategory ?? undefined, sortBy, chapterStart || undefined, chapterEnd || undefined)
      .then((data) => {
        if (cancelled) return
        setEntries(data.entries)
      })
      .catch(() => {
        if (!cancelled) setEntries([])
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId, activeCategory, sortBy, refreshKey, chapterStart, chapterEnd])

  // Filtered entries by search
  const filteredEntries = useMemo(() => {
    if (!search.trim()) return entries
    const q = search.toLowerCase()
    return entries.filter((e) => e.name.toLowerCase().includes(q) || (e.definition ?? "").toLowerCase().includes(q))
  }, [entries, search])

  // Build tree entries for hierarchy view
  interface TreeEntry extends EncEntry {
    depth: number
    hasChildren: boolean
    isExpanded: boolean
  }

  const treeEntries = useMemo((): TreeEntry[] => {
    if (sortBy !== "hierarchy" || search.trim()) return []

    const locations = filteredEntries.filter((e) => e.type === "location")
    const nameSet = new Set(locations.map((e) => e.name))
    const entryMap = new Map(locations.map((e) => [e.name, e]))

    // Build children map
    const childrenMap = new Map<string, string[]>()
    for (const e of locations) {
      if (e.parent && nameSet.has(e.parent)) {
        const children = childrenMap.get(e.parent) ?? []
        children.push(e.name)
        childrenMap.set(e.parent, children)
      }
    }

    // Sort children alphabetically
    for (const [, children] of childrenMap) {
      children.sort()
    }

    // Identify roots
    const roots = locations
      .filter((e) => !e.parent || !nameSet.has(e.parent))
      .map((e) => e.name)
      .sort()

    // DFS with expand/collapse
    const result: TreeEntry[] = []
    const visited = new Set<string>()

    const dfs = (name: string, depth: number) => {
      if (visited.has(name)) return
      visited.add(name)
      const entry = entryMap.get(name)
      if (!entry) return
      const children = childrenMap.get(name) ?? []
      const isExpanded = expandedNodes.has(name)
      result.push({
        ...entry,
        depth: entry.depth ?? depth,
        hasChildren: children.length > 0,
        isExpanded,
      })
      if (isExpanded) {
        for (const child of children) {
          dfs(child, (entry.depth ?? depth) + 1)
        }
      }
    }

    for (const root of roots) {
      dfs(root, 0)
    }

    // Add truly disconnected locations (not children of collapsed parents)
    for (const e of locations) {
      if (!visited.has(e.name)) {
        // If parent is in the list, this node is hidden under a collapsed parent — skip
        if (e.parent && nameSet.has(e.parent)) continue
        const children = childrenMap.get(e.name) ?? []
        result.push({
          ...e,
          depth: e.depth ?? 0,
          hasChildren: children.length > 0,
          isExpanded: expandedNodes.has(e.name),
        })
      }
    }

    return result
  }, [filteredEntries, sortBy, expandedNodes, search])

  const toggleExpand = useCallback((name: string) => {
    setExpandedNodes((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })
  }, [])

  // Virtual list setup
  const listContainerRef = useRef<HTMLDivElement>(null)
  const isTreeView = sortBy === "hierarchy" && !search.trim() && treeEntries.length > 0
  const virtualItemCount = isTreeView ? treeEntries.length : filteredEntries.length
  const virtualizer = useVirtualizer({
    count: virtualItemCount,
    getScrollElement: () => listContainerRef.current,
    estimateSize: () => (isTreeView ? 40 : 48),
    overscan: 15,
  })

  const handleEntryClick = useCallback(
    (entry: EncEntry) => {
      if (entry.type === "concept") {
        // Show concept detail
        if (!novelId) return
        // 打开新概念前重置编辑态，避免把上一个概念的编辑输入泄漏到这里
        setConceptEditMode(null)
        setConceptEditValue("")
        fetchConceptDetail(novelId, entry.name).then((data) =>
          setConceptDetail(data as unknown as ConceptDetail),
        )
      } else {
        openEntityCard(entry.name, entry.type as "person" | "location" | "item" | "org")
      }
    },
    [novelId, openEntityCard],
  )

  const submitConceptEdit = useCallback(async () => {
    if (!novelId || !conceptDetail || !conceptEditMode) return
    const v = conceptEditValue.trim()
    if (!v || v === (conceptEditMode === "rename" ? conceptDetail.name : conceptDetail.category)) {
      setConceptEditMode(null)
      return
    }
    setConceptEditBusy(true)
    try {
      if (conceptEditMode === "rename") {
        await conceptRename(novelId, conceptDetail.name, v)
      } else {
        await conceptRecategory(novelId, conceptDetail.name, v)
      }
      setConceptEditMode(null)
      setConceptDetail(null)
      setRefreshKey((k) => k + 1)
    } catch { /* keep panel open on error */ }
    finally { setConceptEditBusy(false) }
  }, [novelId, conceptDetail, conceptEditMode, conceptEditValue])

  const handleConceptDelete = useCallback(async () => {
    if (!novelId || !conceptDetail) return
    setConceptEditBusy(true)
    try {
      await conceptDelete(novelId, conceptDetail.name)
      setConceptDetail(null)
      setRefreshKey((k) => k + 1)
    } catch { /* ignore */ }
    finally { setConceptEditBusy(false) }
  }, [novelId, conceptDetail])

  const categoryItems = useMemo(() => {
    if (!stats) return []
    const items: { key: string | null; label: string; count: number; indent: number }[] = [
      { key: null, label: "全部", count: stats.total, indent: 0 },
      { key: "person", label: "人物", count: stats.person, indent: 1 },
      { key: "location", label: "地点", count: stats.location, indent: 1 },
      { key: "item", label: "物品", count: stats.item, indent: 1 },
      { key: "org", label: "组织", count: stats.org, indent: 1 },
      { key: "concept", label: "概念", count: stats.concept, indent: 1 },
    ]
    // Add concept sub-categories
    for (const [cat, count] of Object.entries(stats.concept_categories)) {
      items.push({ key: cat, label: cat, count, indent: 2 })
    }
    // World view special entry
    items.push({ key: "__worldview__", label: "世界观", count: 0, indent: 0 })
    // User edits (manual alias merges/splits)
    items.push({ key: "__myedits__", label: "我的修正", count: 0, indent: 0 })
    return items
  }, [stats])

  // 概念子分类数量（「更多分类」按钮角标）
  const conceptCatCount = useMemo(
    () => categoryItems.filter((i) => i.indent >= 2).length,
    [categoryItems],
  )

  // Load world structure when worldview tab is selected
  useEffect(() => {
    if (!novelId || activeCategory !== "__worldview__") return
    fetchWorldStructure(novelId).then(setWorldStructure)
  }, [novelId, activeCategory])

  return (
    <div className="flex h-full flex-col">
      {/* 杂志式页头：eyebrow + 衬线大标题 + 引导语（warm-editorial hero） */}
      <div className="shrink-0 px-6 sm:px-8 pt-6 pb-4 border-b border-stone-100">
        <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-emerald-600">
          设定集 · 百科
        </div>
        <div className="mt-2 flex items-end justify-between gap-4">
          <div className="min-w-0">
            <h1 className="font-display text-[28px] leading-tight font-bold text-stone-900">
              {activeCategory === "__worldview__"
                ? "世界观"
                : activeCategory === "__myedits__"
                  ? "我的修正"
                  : categoryItems.find((c) => c.key === activeCategory)?.label ?? "百科"}
            </h1>
            <p className="mt-1.5 max-w-xl text-[13px] leading-relaxed text-stone-500">
              你的小说世界里出现过的每一个人、每一个地方、每一件物品——
              {stats ? `共 ${stats.total} 个条目，按出场顺序整理。` : "由 AI 逐章提取整理。"}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <div className="font-display text-3xl font-bold tabular-nums text-stone-900">
              {stats?.total ?? "—"}
            </div>
            <div className="text-[10px] uppercase tracking-wider text-stone-400">条目总数</div>
          </div>
        </div>
      </div>

      {/* 世界规则（故事圣经）：建书时设定的硬规则 */}
      {bible?.world_rules && bible.world_rules.length > 0 && (
        <div className="shrink-0 px-6 sm:px-8 pt-3">
          <PlanningSection title="世界规则（故事圣经）">
            <ul className="space-y-1">
              {bible.world_rules.map((r, i) => (
                <li key={i} className="flex items-start gap-2 text-xs leading-relaxed text-stone-600">
                  <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-amber-500" />
                  {r}
                </li>
              ))}
            </ul>
          </PlanningSection>
        </div>
      )}

      {/* 分类胶囊横排：主分类常驻，概念子分类收纳进「更多分类」 */}
      <div className="shrink-0 px-6 sm:px-8 py-3 border-b border-stone-100">
        <div className="flex flex-wrap items-center gap-2">
          {categoryItems.map((item) => {
            // 概念子分类（indent 2）默认收纳，点击「更多分类」才展开；当前激活的子分类始终可见
            if (item.indent >= 2 && !showConceptCats && activeCategory !== item.key) return null;
            const active = activeCategory === item.key
            return (
              <button
                key={item.key ?? "all"}
                onClick={() => setActiveCategory(item.key)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs transition-all",
                  active
                    ? "bg-emerald-600 text-white font-medium shadow-sm"
                    : "border border-stone-200 bg-[var(--c-surface)] text-stone-600 hover:border-emerald-300 hover:text-emerald-700",
                )}
              >
                {item.indent > 0 && item.key && TYPE_COLORS[item.key] && (
                  <span
                    className="inline-block size-1.5 rounded-full"
                    style={{ backgroundColor: active ? "#fff" : TYPE_COLORS[item.key] }}
                  />
                )}
                {item.label}
                {item.count > 0 && (
                  <span className={cn("tabular-nums", active ? "text-emerald-100" : "text-stone-400")}>
                    {item.count}
                  </span>
                )}
              </button>
            )
          })}
          <button
            onClick={() => setShowConceptCats((v) => !v)}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border border-dashed px-3 py-1.5 text-xs transition-colors",
              showConceptCats
                ? "border-emerald-300 text-emerald-700 bg-emerald-50/50"
                : "border-stone-300 text-stone-500 hover:border-emerald-300 hover:text-emerald-700",
            )}
          >
            {showConceptCats ? '收起分类' : '更多分类'}
            <span className="text-stone-400">({conceptCatCount})</span>
          </button>
          <div className="ml-auto flex items-center">
            <Input
              type="text"
              placeholder="搜索实体、概念…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-9 w-56 rounded-full border-stone-200 bg-[var(--c-surface)] pl-4 text-xs focus:ring-2 focus:ring-emerald-200"
            />
          </div>
        </div>
      </div>

      <div className="flex flex-1 overflow-hidden">
        {/* Middle: Entry list */}
        <div ref={listContainerRef} className="flex-1 overflow-auto">
          {/* Sort controls */}
          <div className={cn("flex items-center gap-2 border-b border-stone-50 px-6 sm:px-8 py-2 sticky top-0 bg-[var(--c-surface)] z-10", (activeCategory === "__worldview__" || activeCategory === "__myedits__") && "hidden")}>
            <span className="text-[10px] uppercase tracking-wider text-stone-400">排序</span>
            <Button
              variant={sortBy === "name" ? "default" : "outline"}
              size="xs"
              onClick={() => setSortBy("name")}
            >
              名称
            </Button>
            <Button
              variant={sortBy === "chapter" ? "default" : "outline"}
              size="xs"
              onClick={() => setSortBy("chapter")}
            >
              章节
            </Button>
            <Button
              variant={sortBy === "mentions" ? "default" : "outline"}
              size="xs"
              onClick={() => setSortBy("mentions")}
            >
              热度
            </Button>
            {activeCategory === "location" && (
              <Button
                variant={sortBy === "hierarchy" ? "default" : "outline"}
                size="xs"
                onClick={() => setSortBy("hierarchy")}
              >
                层级
              </Button>
            )}
            {activeCategory === "location" && sortBy === "hierarchy" && (
              <Button
                variant="outline"
                size="xs"
                disabled={rebuilding}
                onClick={() => {
                  if (!novelId || rebuilding) return
                  setRebuilding(true)
                  setRebuildProgress("正在初始化...")
                  rebuildHierarchy(novelId, setRebuildProgress)
                    .then((res) => {
                      if (res.changes.length === 0) {
                        setToast("层级无变化")
                        setTimeout(() => setToast(null), 4000)
                      } else {
                        setRebuildResult(res)
                        setSelectedChanges(new Set(res.changes.map((c, i) => c.auto_select ? i : -1).filter(i => i >= 0)))
                      }
                    })
                    .catch(() => {
                      setToast("层级重建失败")
                      setTimeout(() => setToast(null), 4000)
                    })
                    .finally(() => {
                      setRebuilding(false)
                      setRebuildProgress("")
                    })
                }}
              >
                {rebuilding ? "重建中..." : "重建层级"}
              </Button>
            )}
            <div className="flex-1" />
            {rebuilding && rebuildProgress && (
              <span className="text-xs text-emerald-600 animate-pulse">{rebuildProgress}</span>
            )}
            {toast && (
              <span className="text-xs text-green-600">{toast}</span>
            )}
            {/* 章节范围筛选 */}
            <div className="flex items-center gap-1.5 text-xs text-stone-500">
              <span className="text-[10px] uppercase tracking-wider text-stone-400">章节</span>
              <input
                type="number"
                min={1}
                value={chapterStart ?? ""}
                onChange={(e) => setChapterStart(e.target.value ? Number(e.target.value) : null)}
                placeholder="起"
                className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
              />
              <span className="text-stone-300">–</span>
              <input
                type="number"
                min={1}
                value={chapterEnd ?? ""}
                onChange={(e) => setChapterEnd(e.target.value ? Number(e.target.value) : null)}
                placeholder="止"
                className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
              />
              {(chapterStart || chapterEnd) && (
                <button
                  onClick={() => { setChapterStart(null); setChapterEnd(null); }}
                  className="text-stone-400 hover:text-rose-500 transition"
                  title="清除章节筛选"
                >
                  ✕
                </button>
              )}
            </div>
            <span className="text-xs text-muted-foreground">
              {filteredEntries.length} 条目
            </span>
          </div>

          {activeCategory === "__myedits__" ? (
            <MyEditsPanel novelId={novelId!} onOpenEntity={(name) => openEntityCard(name, "person")} />
          ) : activeCategory === "__worldview__" ? (
            <div className="p-4 space-y-4">
              {!worldStructure ? (
                <p className="text-muted-foreground text-sm">加载中...</p>
              ) : (
                <>
                  {/* Layers */}
                  <div>
                    <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide mb-2">世界层级</h4>
                    <div className="space-y-2">
                      {worldStructure.layers.map((layer) => (
                        <div key={layer.layer_id} className="rounded-lg border border-stone-200/80 p-3 hover:border-stone-300 transition-colors">
                          <div className="flex items-center gap-2 mb-1">
                            <span className="text-sm font-medium">{layer.name}</span>
                            <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-stone-100 text-stone-500">{layer.layer_type}</span>
                          </div>
                          {layer.description && <p className="text-xs text-stone-500">{layer.description}</p>}
                          {layer.regions.length > 0 && (
                            <div className="mt-1 text-xs text-stone-500">
                              {layer.regions.length} 区域: {layer.regions.map((r) => r.name).join("、")}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Portals */}
                  {worldStructure.portals.length > 0 && (
                    <div>
                      <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide mb-2">传送门 ({worldStructure.portals.length})</h4>
                      <div className="space-y-1">
                        {worldStructure.portals.map((p, i) => (
                          <div key={i} className="text-xs">
                            <span className="font-medium">{p.name}</span>
                            <span className="text-muted-foreground"> {p.source_location} → {p.target_location}</span>
                            {p.is_bidirectional && <span className="text-muted-foreground"> (双向)</span>}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Spatial scale */}
                  {worldStructure.spatial_scale && (
                    <div>
                      <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide mb-1">空间尺度</h4>
                      <span className="text-sm">{worldStructure.spatial_scale}</span>
                    </div>
                  )}

                  {/* Genre */}
                  {worldStructure.novel_genre_hint && (
                    <div>
                      <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide mb-1">类型</h4>
                      <span className="text-sm">{worldStructure.novel_genre_hint}</span>
                    </div>
                  )}

                  {/* Location stats */}
                  <div className="grid grid-cols-2 gap-2">
                    <div className="rounded-lg bg-stone-50 p-3 text-sm">
                      <span className="text-stone-500 text-xs block">父子关系</span>
                      <span className="font-display font-bold">{Object.keys(worldStructure.location_parents).length}</span>
                    </div>
                    <div className="rounded-lg bg-stone-50 p-3 text-sm">
                      <span className="text-stone-500 text-xs block">层级分类</span>
                      <span className="font-display font-bold">{Object.keys(worldStructure.location_tiers).length}</span>
                    </div>
                  </div>
                </>
              )}
            </div>
          ) : loading ? (
            <div className="flex items-center justify-center h-40">
              <p className="text-stone-400 text-sm">加载中…</p>
            </div>
          ) : filteredEntries.length === 0 ? (
            <div className="flex flex-col items-center justify-center h-40 gap-2 text-stone-400">
              <BookOpen size={22} strokeWidth={1.5} className="text-stone-300" />
              <p className="text-xs">
                {search ? "没有匹配的条目" : "该分类下还没有条目。完成章节分析后，实体和概念会自动出现在这里。"}
              </p>
            </div>
          ) : virtualItemCount === 0 ? null : isTreeView ? (
            <div
              style={{ height: `${virtualizer.getTotalSize()}px`, position: "relative" }}
            >
              {virtualizer.getVirtualItems().map((virtualRow) => {
                const entry = treeEntries[virtualRow.index]
                return (
                  <div
                    key={virtualRow.key}
                    style={{
                      position: "absolute",
                      top: 0,
                      left: 0,
                      width: "100%",
                      transform: `translateY(${virtualRow.start}px)`,
                      paddingLeft: `${entry.depth * 20 + 16}px`,
                    }}
                    className="group flex items-center gap-2 rounded-lg px-2 py-2 pr-4 hover:bg-emerald-50/40 cursor-pointer transition-colors border-b border-stone-50"
                    onClick={() => handleEntryClick(entry)}
                  >
                    {entry.hasChildren ? (
                      <button
                        className="w-4 text-xs text-stone-400 hover:text-stone-700 flex-shrink-0"
                        onClick={(e) => {
                          e.stopPropagation()
                          toggleExpand(entry.name)
                        }}
                      >
                        {entry.isExpanded ? "\u25BC" : "\u25B6"}
                      </button>
                    ) : (
                      <span className="w-4 flex-shrink-0" />
                    )}
                    <span
                      className="inline-block size-2.5 rounded-full flex-shrink-0"
                      style={{ backgroundColor: TYPE_COLORS.location }}
                    />
                    <span className="text-sm font-medium truncate">{entry.name}</span>
                    {conflictMap[entry.name] && (
                      <span
                        className="inline-block size-2 rounded-full bg-red-500 flex-shrink-0"
                        title={conflictMap[entry.name].map((c) => c.description).join("; ")}
                      />
                    )}
                    {entry.variant_hint && (
                      <span className="text-[10px] px-1 py-0.5 rounded flex-shrink-0 bg-amber-500/15 text-amber-600 dark:text-amber-400" title={entry.variant_hint.note}>
                        {entry.variant_hint.variant_type === "typo" ? "疑似笔误" : "字形变体"} → {entry.variant_hint.canonical}
                      </span>
                    )}
                    {entry.tier && TIER_LABELS[entry.tier] && (
                      <span className={cn("text-[10px] px-1 py-0.5 rounded flex-shrink-0", TIER_COLORS[entry.tier] ?? "bg-stone-100 text-stone-500")}>
                        {TIER_LABELS[entry.tier]}
                      </span>
                    )}
                    {entry.definition && (
                      <span className="text-xs text-stone-500 truncate flex-1 min-w-0">
                        {entry.definition}
                      </span>
                    )}
                    <span className="text-[10px] text-stone-400 flex-shrink-0 ml-auto">
                      Ch.{entry.first_chapter}
                    </span>
                  </div>
                )
              })}
            </div>
          ) : (
            /* 普通视图：卡片网格（设计稿 S3） */
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 px-4 pb-6">
              {filteredEntries.map((entry) => (
                <div
                  key={entry.name}
                  className="group cursor-pointer rounded-xl border border-stone-200/80 bg-[var(--c-surface)] p-4 transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-[0_12px_28px_-12px_rgba(24,39,32,0.15)]"
                  onClick={() => handleEntryClick(entry)}
                >
                  <div className="flex items-center gap-2">
                    <span
                      className="inline-block size-2 rounded-full flex-shrink-0"
                      style={{ backgroundColor: TYPE_COLORS[entry.type] ?? "#6b7280" }}
                    />
                    <span className="font-display text-[15px] font-bold text-stone-900 truncate">{entry.name}</span>
                    <span className="ml-auto shrink-0 rounded-full bg-stone-100 px-2 py-0.5 text-[10px] text-stone-500">
                      {TYPE_LABELS[entry.type] ?? entry.category}
                    </span>
                  </div>
                  {entry.variant_hint && (
                    <span className="mt-1.5 inline-block rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-600" title={entry.variant_hint.note}>
                      {entry.variant_hint.variant_type === "typo" ? "疑似笔误" : "字形变体"} → {entry.variant_hint.canonical}
                    </span>
                  )}
                  {entry.definition ? (
                    <p className="mt-2 text-xs leading-relaxed text-stone-500 line-clamp-2">
                      {entry.definition}
                    </p>
                  ) : (
                    <p className="mt-2 text-xs italic text-stone-400 line-clamp-1">暂无定义</p>
                  )}
                  <div className="mt-2.5 flex items-center gap-2 text-[10px] text-stone-400">
                    <span>首次出现 第{entry.first_chapter}章</span>
                    {(entry.chapter_count ?? 0) > 0 && (
                      <>
                        <span className="text-stone-200">·</span>
                        <span>出场 {entry.chapter_count} 章</span>
                      </>
                    )}
                    {entry.type === "location" && entry.tier && TIER_LABELS[entry.tier] && (
                      <>
                        <span className="text-stone-200">·</span>
                        <span className={cn("rounded px-1 py-0.5", TIER_COLORS[entry.tier] ?? "bg-stone-100 text-stone-500")}>
                          {TIER_LABELS[entry.tier]}
                        </span>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Right: Concept detail —— 与 EntityCardDrawer 统一：fixed 右侧滑出抽屉 */}
        {conceptDetail && (
          <>
            <div
              className="fixed inset-0 z-40 bg-black/20"
              onClick={() => { setConceptDetail(null); setConceptEditMode(null) }}
            />
            <div className="fixed top-0 right-0 z-50 flex h-screen w-full flex-col border-l border-stone-200 bg-[var(--c-surface)] shadow-lg sm:w-[420px]">
              {/* 头部（固定） */}
              <div className="flex shrink-0 items-center gap-2 border-b border-stone-100 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <h3 className="font-display truncate text-base font-bold text-stone-900">{conceptDetail.name}</h3>
                </div>
                <button
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition"
                  onClick={() => { setConceptDetail(null); setConceptEditMode(null) }}
                  aria-label="关闭"
                >
                  ✕
                </button>
              </div>

              {/* 内容（滚动） */}
              <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-4">
                {/* Edit actions (concept editing — issue #26 #1) */}
                {conceptEditMode ? (
                  <div className="mb-3 flex items-center gap-1.5">
                    <Input
                      className="h-7 text-xs"
                      value={conceptEditValue}
                      onChange={(e) => setConceptEditValue(e.target.value)}
                      placeholder={conceptEditMode === "rename" ? "新名称" : "新分类"}
                      autoFocus
                      onKeyDown={(e) => { if (e.key === "Enter") submitConceptEdit() }}
                    />
                    <Button size="xs" onClick={submitConceptEdit} disabled={conceptEditBusy}>确认</Button>
                    <Button size="xs" variant="ghost" onClick={() => setConceptEditMode(null)} disabled={conceptEditBusy}>取消</Button>
                  </div>
                ) : (
                  <div className="mb-3 flex items-center gap-2 text-xs">
                    <button className="text-stone-500 hover:text-emerald-700 hover:underline transition"
                      onClick={() => { setConceptEditMode("rename"); setConceptEditValue(conceptDetail.name) }}>改名</button>
                    <button className="text-stone-500 hover:text-emerald-700 hover:underline transition"
                      onClick={() => { setConceptEditMode("recategory"); setConceptEditValue(conceptDetail.category) }}>改分类</button>
                    <button className="text-stone-500 hover:text-red-600 hover:underline transition"
                      onClick={handleConceptDelete} disabled={conceptEditBusy}
                      title="删除该概念(可在「我的修正」撤销)">删除</button>
                  </div>
                )}

                <div className="space-y-4">
                  {/* Category */}
                  <div>
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 block mb-1">分类</span>
                    <span className="text-xs px-2 py-0.5 rounded-full bg-stone-100 text-stone-600">
                      {conceptDetail.category}
                    </span>
                    <button
                      className="text-xs text-stone-500 ml-2 hover:text-emerald-700 hover:underline cursor-pointer transition"
                      onClick={() => navigate(novelPath(novelId!, "read", `chapter=${conceptDetail.first_chapter}`))}
                    >
                      首次出现: 第{conceptDetail.first_chapter}章
                    </button>
                  </div>

                  {/* Definition */}
                  <div>
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 block mb-1">定义</span>
                    <p className="text-sm leading-relaxed text-stone-700">{conceptDetail.definition}</p>
                  </div>

                  {/* Excerpts */}
                  {conceptDetail.excerpts.length > 0 && (
                    <div>
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 block mb-1.5">
                        原文摘录 ({conceptDetail.excerpts.length})
                      </span>
                      <div className="space-y-2">
                        {conceptDetail.excerpts.map((ex, i) => (
                          <div key={i} className="rounded-r-lg border-l-2 border-emerald-200 bg-stone-50/60 px-2.5 py-1.5 text-xs">
                            <p className="text-stone-600">{ex.text}</p>
                            <button
                              className="text-[10px] text-stone-400 hover:text-emerald-700 hover:underline cursor-pointer transition"
                              onClick={() => navigate(novelPath(novelId!, "read", `chapter=${ex.chapter}`))}
                            >
                              — 第{ex.chapter}章
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Related concepts */}
                  {conceptDetail.related_concepts.length > 0 && (
                    <div>
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 block mb-1.5">
                        关联概念 ({conceptDetail.related_concepts.length})
                      </span>
                      <div className="flex flex-wrap gap-1.5">
                        {conceptDetail.related_concepts.map((c) => (
                          <button
                            key={c}
                            className="rounded-full border border-stone-200 px-2.5 py-0.5 text-xs text-stone-600 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-700"
                            onClick={() => {
                              if (!novelId) return
                              setConceptEditMode(null)
                              setConceptEditValue("")
                              fetchConceptDetail(novelId, c).then((d) =>
                                setConceptDetail(d as unknown as ConceptDetail),
                              )
                            }}
                          >
                            {c}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Related entities */}
                  {conceptDetail.related_entities.length > 0 && (
                    <div>
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 block mb-1.5">
                        关联实体 ({conceptDetail.related_entities.length})
                      </span>
                      <div className="space-y-1">
                        {conceptDetail.related_entities.map((e) => (
                          <div key={e.name} className="text-xs flex items-center gap-1">
                            <button
                              className="text-emerald-700 hover:underline transition"
                              onClick={() =>
                                openEntityCard(e.name, e.type as "person" | "location" | "item" | "org")
                              }
                            >
                              {e.name}
                            </button>
                            <button
                              className="text-stone-400 hover:text-emerald-700 hover:underline cursor-pointer transition"
                              onClick={() => navigate(novelPath(novelId!, "read", `chapter=${e.chapter}`))}
                            >
                              (Ch.{e.chapter})
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </div>

      {novelId && <EntityCardDrawer novelId={novelId} />}

      {/* Hierarchy changes preview Dialog */}
      <Dialog open={rebuildResult !== null} onOpenChange={(open) => { if (!open) setRebuildResult(null) }}>
        <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col">
          <DialogHeader>
            <DialogTitle>层级变更预览</DialogTitle>
            {rebuildResult && (
              <div className="flex items-center gap-3 text-xs text-muted-foreground pt-1">
                <span className="text-green-600">+{rebuildResult.summary.added} 新增</span>
                <span className="text-yellow-600">~{rebuildResult.summary.changed} 变更</span>
                <span className="text-red-600">-{rebuildResult.summary.removed} 移除</span>
                <span className="mx-1">|</span>
                <span>根节点 {rebuildResult.summary.old_root_count} → {rebuildResult.summary.new_root_count}</span>
                {rebuildResult.summary.scene_analysis_used && <span className="px-1 py-0.5 rounded bg-emerald-100 text-emerald-700 dark:bg-emerald-900 dark:text-emerald-300">场景分析</span>}
                {rebuildResult.summary.llm_review_used && <span className="px-1 py-0.5 rounded bg-purple-100 text-purple-700 dark:bg-purple-900 dark:text-purple-300">LLM审查</span>}
              </div>
            )}
          </DialogHeader>

          {rebuildResult && (
            <div className="flex-1 overflow-auto border rounded-md">
              <table className="w-full text-xs">
                <thead className="bg-muted/50 sticky top-0">
                  <tr>
                    <th className="w-8 px-2 py-1.5 text-left">
                      <input
                        type="checkbox"
                        checked={selectedChanges.size === rebuildResult.changes.length}
                        ref={(el) => { if (el) el.indeterminate = selectedChanges.size > 0 && selectedChanges.size < rebuildResult.changes.length }}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setSelectedChanges(new Set(rebuildResult.changes.map((_, i) => i)))
                          } else {
                            setSelectedChanges(new Set())
                          }
                        }}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-left">地点</th>
                    <th className="px-2 py-1.5 text-left">原父级</th>
                    <th className="w-6 px-1 py-1.5" />
                    <th className="px-2 py-1.5 text-left">新父级</th>
                    <th className="w-16 px-2 py-1.5 text-left">类型</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {rebuildResult.changes.map((change, idx) => (
                    <tr key={change.location} className={cn("hover:bg-muted/30", !change.auto_select && "opacity-60")}>
                      <td className="px-2 py-1.5">
                        <input
                          type="checkbox"
                          checked={selectedChanges.has(idx)}
                          onChange={(e) => {
                            setSelectedChanges((prev) => {
                              const next = new Set(prev)
                              if (e.target.checked) next.add(idx)
                              else next.delete(idx)
                              return next
                            })
                          }}
                        />
                      </td>
                      <td className="px-2 py-1.5 font-medium">
                        {change.location}
                        {change.reason && <span className="block text-[10px] text-muted-foreground font-normal">{change.reason}</span>}
                      </td>
                      <td className="px-2 py-1.5 text-muted-foreground">{change.old_parent ?? "—"}</td>
                      <td className="px-1 py-1.5 text-muted-foreground text-center">→</td>
                      <td className="px-2 py-1.5">{change.new_parent ?? "—"}</td>
                      <td className="px-2 py-1.5">
                        <span className={cn(
                          "px-1.5 py-0.5 rounded text-[10px]",
                          change.change_type === "added" && "bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300",
                          change.change_type === "changed" && "bg-yellow-100 text-yellow-700 dark:bg-yellow-900 dark:text-yellow-300",
                          change.change_type === "removed" && "bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300",
                        )}>
                          {change.change_type === "added" ? "新增" : change.change_type === "changed" ? "变更" : "移除"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <DialogFooter className="flex-row items-center gap-2 sm:flex-row">
            <span className="text-xs text-muted-foreground flex-1">
              已选 {selectedChanges.size} / {rebuildResult?.changes.length ?? 0} 项
            </span>
            <Button variant="outline" size="sm" onClick={() => setRebuildResult(null)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={applying || selectedChanges.size === 0}
              onClick={() => {
                if (!novelId || !rebuildResult || applying) return
                setApplying(true)
                const selected = rebuildResult.changes
                  .filter((_, i) => selectedChanges.has(i))
                  .map((c) => ({ location: c.location, new_parent: c.new_parent }))
                applyHierarchyChanges(novelId, selected, rebuildResult.location_tiers)
                  .then((res) => {
                    setRebuildResult(null)
                    setToast(`层级已更新: ${res.root_count} 个根节点`)
                    setTimeout(() => setToast(null), 4000)
                    // Reload entries to reflect new hierarchy
                    setLoading(true)
                    fetchEncyclopediaEntries(novelId, "location", "hierarchy")
                      .then((data) => setEntries(data.entries))
                      .finally(() => setLoading(false))
                  })
                  .catch(() => {
                    setToast("应用变更失败")
                    setTimeout(() => setToast(null), 4000)
                  })
                  .finally(() => setApplying(false))
              }}
            >
              {applying ? "应用中..." : `应用 ${selectedChanges.size} 项变更`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
