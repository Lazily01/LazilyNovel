import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import { useVirtualizer } from "@tanstack/react-virtual"
import { fetchTimelineData } from "@/api/client"
import { useNavigate } from "react-router-dom"
import { useChapterRangeStore } from "@/stores/chapterRangeStore"
import { useTimelineStore, type FilterType } from "@/stores/timelineStore"
import { useEntityCardStore } from "@/stores/entityCardStore"
import { useVisualizationFocusStore } from "@/stores/visualizationFocusStore"
import { novelPath } from "@/lib/novelPaths"
import { VisualizationLayout } from "@/components/visualization/VisualizationLayout"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"
import { recordTabVisit } from "@/lib/tabTracking"
import { lazy, Suspense } from "react"

const StorylineView = lazy(() => import("./StorylineView"))

interface TimelineEvent {
  id: string
  chapter: number
  summary: string
  type: string
  importance: string
  participants: string[]
  location: string | null
  is_major?: boolean
  emotional_tone?: string | null
}

// Color by event type
function eventColor(type: string): string {
  switch (type) {
    case "战斗": return "#ef4444"
    case "成长": return "#3b82f6"
    case "社交": return "#10b981"
    case "旅行": return "#f97316"
    case "角色登场": return "#8b5cf6"
    case "物品交接": return "#eab308"
    case "组织变动": return "#ec4899"
    case "关系变化": return "#06b6d4"
    default: return "#6b7280"
  }
}

const TONE_COLORS: Record<string, string> = {
  "紧张": "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300",
  "悲伤": "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-300",
  "欢乐": "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-300",
  "温馨": "bg-pink-100 text-pink-700 dark:bg-pink-900/30 dark:text-pink-300",
  "愤怒": "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300",
  "平静": "bg-gray-100 text-gray-600 dark:bg-gray-800/30 dark:text-gray-400",
  "神秘": "bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-300",
  "恐惧": "bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-300",
  "搞笑": "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-300",
}

function importanceSize(importance: string, isMajor?: boolean): number {
  if (isMajor) return 10
  switch (importance) {
    case "high": return 8
    case "medium": return 5
    case "low": return 3
    default: return 4
  }
}

// FilterType imported from timelineStore (without "all" — "all" is UI-only toggle)
const DEFAULT_HIDDEN: FilterType[] = ["角色登场", "物品交接"]

export default function TimelinePage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const { chapterStart, chapterEnd, setAnalyzedRange } = useChapterRangeStore()
  const openEntityCard = useEntityCardStore((s) => s.openCard)
  const setFocusLocation = useVisualizationFocusStore((s) => s.setFocusLocation)

  const [events, setEvents] = useState<TimelineEvent[]>([])
  const [swimlanes, setSwimlanes] = useState<Record<string, string[]>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  // 用户是否手动调整过泳道阈值：仅首次加载应用后端建议值，之后不再覆盖
  const userAdjustedMinSwimlaneRef = useRef(false)

  // Filters — persisted in store across page navigations
  const {
    filterTypes, setFilterTypes,
    filterImportance, setFilterImportance,
    viewMode, setViewMode,
    autoCollapseLow, setAutoCollapseLow,
    minSwimlaneEvents, setMinSwimlaneEvents,
    scrollTop: savedScrollTop, setScrollTop,
  } = useTimelineStore()
  const [selectedEvent, setSelectedEvent] = useState<TimelineEvent | null>(null)
  const [showSwimlanes, setShowSwimlanes] = useState(false)
  const [selectedPersons, setSelectedPersons] = useState<string[]>([])
  const [collapsedChapters, setCollapsedChapters] = useState<Set<number>>(new Set())

  const ALL_CONTENT_TYPES: FilterType[] = ["战斗", "成长", "社交", "旅行", "角色登场", "物品交接", "组织变动", "关系变化", "其他"]
  const SMART_DEFAULTS = new Set<FilterType>(["战斗", "成长", "社交", "旅行", "组织变动", "关系变化", "其他"])

  const toggleTypeFilter = useCallback((type: string) => {
    const prev = useTimelineStore.getState().filterTypes
    if (type === "all") {
      const isAll = ALL_CONTENT_TYPES.every((t) => prev.has(t))
      setFilterTypes(isAll ? new Set(SMART_DEFAULTS) : new Set<FilterType>(ALL_CONTENT_TYPES))
      return
    }
    const next = new Set(prev)
    if (next.has(type as FilterType)) {
      next.delete(type as FilterType)
      setFilterTypes(next.size === 0 ? new Set(SMART_DEFAULTS) : next)
    } else {
      next.add(type as FilterType)
      setFilterTypes(next)
    }
  }, [setFilterTypes])

  const toggleChapterCollapse = useCallback((chapter: number) => {
    setCollapsedChapters((prev) => {
      const next = new Set(prev)
      if (next.has(chapter)) next.delete(chapter)
      else next.add(chapter)
      return next
    })
  }, [])

  const expandAll = useCallback(() => {
    setCollapsedChapters(new Set())
  }, [])

  useEffect(() => { recordTabVisit("timeline") }, [])

  // Load data
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    trackEvent("view_timeline")

    fetchTimelineData(novelId, chapterStart, chapterEnd)
      .then((data) => {
        if (cancelled) return
        const range = data.analyzed_range as number[]
        if (range && range[0] > 0) {
          setAnalyzedRange(range[0], range[1])
        }
        setEvents((data.events as TimelineEvent[]) ?? [])
        setSwimlanes((data.swimlanes as Record<string, string[]>) ?? {})
        const minSl = (data.suggested_min_swimlane as number) ?? 5
        // 仅当用户未手动调整过阈值时应用后端建议值
        if (!userAdjustedMinSwimlaneRef.current) {
          setMinSwimlaneEvents(minSl)
        }
      })
      .catch(() => {
        if (!cancelled) setError("加载失败，请重试")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd, setAnalyzedRange, setMinSwimlaneEvents])

  // Filtered events
  const filteredEvents = useMemo(() => {
    return events.filter((e) => {
      if (!filterTypes.has(e.type as FilterType)) return false
      if (filterImportance === "high" && e.importance !== "high") return false
      if (filterImportance === "medium" && e.importance === "low") return false
      if (selectedPersons.length > 0 && !e.participants.some((p) => selectedPersons.includes(p))) return false
      return true
    })
  }, [events, filterTypes, filterImportance, selectedPersons])

  // Group events by chapter for display
  const chapterGroups = useMemo(() => {
    const groups = new Map<number, TimelineEvent[]>()
    for (const evt of filteredEvents) {
      if (!groups.has(evt.chapter)) groups.set(evt.chapter, [])
      groups.get(evt.chapter)!.push(evt)
    }
    return Array.from(groups.entries()).sort((a, b) => a[0] - b[0])
  }, [filteredEvents])

  // Auto-collapse chapters that only have low-importance events
  const autoCollapsedChapters = useMemo(() => {
    if (!autoCollapseLow) return new Set<number>()
    const auto = new Set<number>()
    for (const [ch, evts] of chapterGroups) {
      if (evts.every((e) => e.importance === "low" && !e.is_major)) {
        auto.add(ch)
      }
    }
    return auto
  }, [chapterGroups, autoCollapseLow])

  const effectiveCollapsed = useMemo(() => {
    const merged = new Set(collapsedChapters)
    for (const ch of autoCollapsedChapters) merged.add(ch)
    return merged
  }, [collapsedChapters, autoCollapsedChapters])

  const collapseAll = useCallback(() => {
    setCollapsedChapters(new Set(chapterGroups.map(([ch]) => ch)))
  }, [chapterGroups])

  // Flatten chapter groups into virtual list items
  type FlatItem =
    | { kind: "chapter"; chapter: number; eventCount: number; isCollapsed: boolean; isAutoCollapsed: boolean }
    | { kind: "event"; event: TimelineEvent }

  const flatItems = useMemo((): FlatItem[] => {
    const items: FlatItem[] = []
    for (const [chapter, evts] of chapterGroups) {
      const isCollapsed = effectiveCollapsed.has(chapter)
      const isAutoCollapsed = autoCollapsedChapters.has(chapter) && !collapsedChapters.has(chapter)
      items.push({ kind: "chapter", chapter, eventCount: evts.length, isCollapsed, isAutoCollapsed })
      if (!isCollapsed) {
        const sorted = [...evts].sort((a, b) => {
          const imp = { high: 3, medium: 2, low: 1 }
          return (imp[b.importance as keyof typeof imp] ?? 0) - (imp[a.importance as keyof typeof imp] ?? 0)
        })
        for (const evt of sorted) {
          items.push({ kind: "event", event: evt })
        }
      }
    }
    return items
  }, [chapterGroups, effectiveCollapsed, autoCollapsedChapters, collapsedChapters])

  const timelineContainerRef = useRef<HTMLDivElement>(null)
  const timelineVirtualizer = useVirtualizer({
    count: flatItems.length,
    getScrollElement: () => timelineContainerRef.current,
    estimateSize: (index) => (flatItems[index].kind === "chapter" ? 32 : 72),
    overscan: 15,
  })

  // Restore scroll position on mount, save on unmount
  useEffect(() => {
    if (savedScrollTop > 0 && timelineContainerRef.current) {
      requestAnimationFrame(() => {
        if (timelineContainerRef.current) {
          timelineContainerRef.current.scrollTop = savedScrollTop
        }
      })
    }
    return () => {
      if (timelineContainerRef.current) {
        setScrollTop(timelineContainerRef.current.scrollTop)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Filtered swimlane persons (above min threshold)
  const filteredPersons = useMemo(
    () => Object.keys(swimlanes)
      .filter((p) => (swimlanes[p]?.length ?? 0) >= minSwimlaneEvents)
      .sort((a, b) => (swimlanes[b]?.length ?? 0) - (swimlanes[a]?.length ?? 0)),
    [swimlanes, minSwimlaneEvents],
  )

  const totalPersons = useMemo(() => Object.keys(swimlanes).length, [swimlanes])

  const handlePersonClick = useCallback(
    (name: string) => openEntityCard(name, "person"),
    [openEntityCard],
  )

  const togglePerson = useCallback((person: string) => {
    setSelectedPersons((prev) =>
      prev.includes(person) ? prev.filter((p) => p !== person) : [...prev, person],
    )
  }, [])

  const EVENT_TYPES: string[] = ["all", "战斗", "成长", "社交", "旅行", "关系变化", "角色登场", "物品交接", "组织变动", "其他"]

  const isAllSelected = useMemo(() => {
    return ALL_CONTENT_TYPES.every((t) => filterTypes.has(t))
  }, [filterTypes])

  return (
    <VisualizationLayout>
      <div className="flex h-full flex-col">
        {/* 页头：eyebrow + 衬线标题 + 事件统计（warm-editorial） */}
        <div className="shrink-0 border-b border-stone-100 px-5 py-3.5 flex items-end justify-between gap-3">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
              可视化 · 时间线
            </div>
            <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">时间线</h1>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-[11px] text-stone-500">
              <b className="font-display text-sm text-stone-900">{filteredEvents.length}</b> / {events.length} 事件
            </span>
            {/* View mode tabs */}
            <div className="flex items-center gap-0.5 rounded-lg bg-stone-100 p-0.5">
              <button
                className={cn(
                  "rounded-md px-2.5 py-1 text-xs font-medium transition",
                  viewMode === "list"
                    ? "bg-white text-stone-900 shadow-sm"
                    : "text-stone-500 hover:text-stone-800"
                )}
                onClick={() => setViewMode("list")}
              >
                ▤ 事件列表
              </button>
              <button
                className={cn(
                  "rounded-md px-2.5 py-1 text-xs font-medium transition",
                  viewMode === "storyline"
                    ? "bg-white text-stone-900 shadow-sm"
                    : "text-stone-500 hover:text-stone-800"
                )}
                onClick={() => setViewMode("storyline")}
              >
                ═ 故事线
              </button>
            </div>
          </div>
        </div>

        {/* Toolbar */}
        <div className="flex items-center gap-3 border-b border-stone-100 px-5 py-2 flex-shrink-0">
          {/* Type filter (multi-select) */}
          <div className="flex items-center gap-1 flex-wrap">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 mr-1">类型</span>
            {EVENT_TYPES.map((t) => {
              const isActive = t === "all" ? isAllSelected : filterTypes.has(t as FilterType)
              const isHiddenDefault = DEFAULT_HIDDEN.includes(t as FilterType)
              return (
                <button
                  key={t}
                  onClick={() => toggleTypeFilter(t)}
                  className={cn(
                    "rounded-md px-2 py-1 text-[11px] font-medium transition border",
                    isActive
                      ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                      : "border-stone-200 text-stone-500 hover:bg-stone-50 hover:text-stone-800",
                    !isActive && isHiddenDefault && "opacity-60",
                  )}
                >
                  {t === "all" ? "全部" : t}
                </button>
              )
            })}
          </div>

          <div className="w-px h-5 bg-stone-200" />

          {/* Importance filter */}
          <div className="flex items-center gap-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-stone-400 mr-1">重要度</span>
            {(["all", "medium", "high"] as const).map((level) => (
              <button
                key={level}
                onClick={() => setFilterImportance(level)}
                className={cn(
                  "rounded-md px-2 py-1 text-[11px] font-medium transition border",
                  filterImportance === level
                    ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                    : "border-stone-200 text-stone-500 hover:bg-stone-50 hover:text-stone-800",
                )}
              >
                {level === "all" ? "全部" : level === "medium" ? "中+" : "仅高"}
              </button>
            ))}
          </div>

          <div className="w-px h-5 bg-stone-200" />

          {/* Auto-collapse toggle */}
          <button
            onClick={() => setAutoCollapseLow(!autoCollapseLow)}
            title="自动折叠仅有低重要度事件的章节"
            className={cn(
              "rounded-md px-2 py-1 text-[11px] font-medium transition border",
              autoCollapseLow
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-stone-200 text-stone-500 hover:bg-stone-50 hover:text-stone-800",
            )}
          >
            自动折叠
          </button>

          <div className="flex-1" />

          <button onClick={collapseAll} className="rounded-md border border-stone-200 px-2 py-1 text-[11px] text-stone-500 transition hover:bg-stone-50 hover:text-stone-800">
            折叠
          </button>
          <button onClick={expandAll} className="rounded-md border border-stone-200 px-2 py-1 text-[11px] text-stone-500 transition hover:bg-stone-50 hover:text-stone-800">
            展开
          </button>

          <button
            onClick={() => setShowSwimlanes(!showSwimlanes)}
            className={cn(
              "rounded-md px-2 py-1 text-[11px] font-medium transition border",
              showSwimlanes
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-stone-200 text-stone-500 hover:bg-stone-50 hover:text-stone-800",
            )}
          >
            泳道
          </button>
        </div>

        {/* Storyline view */}
        {viewMode === "storyline" && (
          <Suspense fallback={<div className="flex items-center justify-center flex-1 text-stone-400 text-sm">加载故事线视图…</div>}>
            <StorylineView
              events={filteredEvents}
              swimlanes={swimlanes}
              novelId={novelId ?? ""}
              filterTypes={filterTypes}
              onToggleType={toggleTypeFilter}
            />
          </Suspense>
        )}

        {/* List view */}
        {viewMode === "list" && <div className="flex flex-1 overflow-hidden">
          {/* Main timeline area */}
          <div ref={timelineContainerRef} className="flex-1 overflow-auto">
            {loading && (
              <div className="flex items-center justify-center h-full">
                <p className="text-stone-400">正在加载时间线…</p>
              </div>
            )}

            {error && (
              <div className="flex flex-col items-center justify-center h-full gap-2 text-red-500">
                <p className="text-xs">{error}</p>
              </div>
            )}

            {!loading && !error && events.length === 0 && (
              <div className="flex flex-col items-center justify-center h-full gap-2.5 text-stone-400">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
                  <ClockIcon className="text-stone-300" />
                </div>
                <p className="text-xs">完成章节分析后，事件会按时间顺序自动排布在这里</p>
              </div>
            )}

            {!loading && !error && flatItems.length > 0 && (
              <div className="p-4">
                {/* Legend */}
                <div className="flex items-center gap-3 mb-4 text-[10px] text-stone-400 flex-wrap">
                  {[
                    { label: "战斗", color: "#ef4444" },
                    { label: "成长", color: "#3b82f6" },
                    { label: "社交", color: "#10b981" },
                    { label: "旅行", color: "#f97316" },
                    { label: "关系变化", color: "#06b6d4" },
                    { label: "角色登场", color: "#8b5cf6" },
                    { label: "物品交接", color: "#eab308" },
                    { label: "组织变动", color: "#ec4899" },
                    { label: "其他", color: "#6b7280" },
                  ].map((item) => (
                    <span key={item.label} className="flex items-center gap-1">
                      <span
                        className="inline-block size-2 rounded-full"
                        style={{ backgroundColor: item.color }}
                      />
                      {item.label}
                    </span>
                  ))}
                  <span className="ml-2">●大=关键 ●中=中 ·小=低</span>
                </div>

                {/* Virtualized Timeline */}
                <div
                  className="relative"
                  style={{ height: `${timelineVirtualizer.getTotalSize()}px` }}
                >
                  {/* Vertical timeline line */}
                  <div className="absolute left-[60px] top-0 bottom-0 w-px bg-stone-200" />

                  {timelineVirtualizer.getVirtualItems().map((virtualRow) => {
                    const item = flatItems[virtualRow.index]
                    if (item.kind === "chapter") {
                      return (
                        <div
                          key={virtualRow.key}
                          style={{
                            position: "absolute",
                            top: 0,
                            left: 0,
                            width: "100%",
                            transform: `translateY(${virtualRow.start}px)`,
                          }}
                          className="flex items-center gap-3 py-1 cursor-pointer select-none"
                          onClick={() => toggleChapterCollapse(item.chapter)}
                        >
                          <span className="text-xs font-mono text-stone-400 w-[52px] text-right">
                            Ch.{item.chapter}
                          </span>
                          <div className="size-2.5 rounded-full bg-stone-300 z-10" />
                          <span className="text-[10px] text-stone-500">
                            {item.eventCount} 事件 {item.isCollapsed ? "▸" : "▾"}
                            {item.isAutoCollapsed && (
                              <span className="ml-1 text-yellow-600 dark:text-yellow-400">(低)</span>
                            )}
                          </span>
                        </div>
                      )
                    }
                    const evt = item.event
                    return (
                      <div
                        key={virtualRow.key}
                        style={{
                          position: "absolute",
                          top: 0,
                          left: 0,
                          width: "100%",
                          transform: `translateY(${virtualRow.start}px)`,
                          paddingLeft: "72px",
                        }}
                        className="pr-4 pb-1.5"
                      >
                        <div
                          className={cn(
                            "flex items-start gap-2 rounded-lg border p-2 cursor-pointer transition-colors",
                            selectedEvent?.id === evt.id
                              ? "border-emerald-300 bg-emerald-50/50"
                              : "border-stone-200/70 hover:border-emerald-200 hover:bg-emerald-50/30",
                          )}
                          onClick={() => setSelectedEvent(selectedEvent?.id === evt.id ? null : evt)}
                        >
                          <span
                            className={cn(
                              "rounded-full flex-shrink-0 mt-1",
                              evt.is_major && "ring-2 ring-offset-1 ring-emerald-300/60",
                            )}
                            style={{
                              width: importanceSize(evt.importance, evt.is_major) * 2,
                              height: importanceSize(evt.importance, evt.is_major) * 2,
                              backgroundColor: eventColor(evt.type),
                            }}
                          />
                          <div className="flex-1 min-w-0">
                            <p className="text-sm leading-snug text-stone-800">{evt.summary}</p>
                            <div className="flex items-center gap-2 mt-1 flex-wrap">
                              <span
                                className="text-[10px] px-1.5 py-0.5 rounded-full"
                                style={{
                                  backgroundColor: eventColor(evt.type) + "20",
                                  color: eventColor(evt.type),
                                }}
                              >
                                {evt.type}
                              </span>
                              {evt.is_major && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-purple-50 text-purple-600 dark:bg-purple-950/30">
                                  关键
                                </span>
                              )}
                              {!evt.is_major && evt.importance === "high" && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-red-50 text-red-600 dark:bg-red-950/30">
                                  重要
                                </span>
                              )}
                              {evt.emotional_tone && (
                                <span className={cn(
                                  "text-[10px] px-1.5 py-0.5 rounded-full",
                                  TONE_COLORS[evt.emotional_tone] ?? "bg-stone-100 text-stone-500",
                                )}>
                                  {evt.emotional_tone}
                                </span>
                              )}
                              {evt.location && (
                                <button
                                  className="text-[10px] text-emerald-700 hover:underline transition"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    setFocusLocation(evt.location!, "timeline")
                                    if (novelId) navigate(novelPath(novelId, "map"))
                                  }}
                                >
                                  📍 {evt.location}
                                </button>
                              )}
                            </div>
                            {selectedEvent?.id === evt.id && evt.participants.length > 0 && (
                              <div className="mt-2 flex items-center gap-1.5 flex-wrap">
                                <span className="text-[10px] text-stone-400">参与者:</span>
                                {evt.participants.map((p) => (
                                  <button
                                    key={p}
                                    className="text-[10px] text-emerald-700 hover:underline transition"
                                    onClick={(e) => { e.stopPropagation(); handlePersonClick(p) }}
                                  >
                                    {p}
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Swimlane sidebar */}
          {showSwimlanes && (
            <div className="w-64 flex-shrink-0 border-l border-stone-100 overflow-auto bg-[var(--c-surface)]/60">
              <div className="p-3">
                <h3 className="font-display text-sm font-bold text-stone-900 mb-1">人物泳道</h3>
                <p className="text-[10px] text-stone-400 mb-2.5">
                  选择人物筛选其相关事件
                </p>

                {/* Min event threshold */}
                <div className="flex items-center gap-2 mb-3">
                  <span className="text-[10px] text-stone-400">最少事件</span>
                  <div className="flex items-center gap-1">
                    {[1, 3, 5, 10].map((n) => (
                      <button
                        key={n}
                        onClick={() => {
                          userAdjustedMinSwimlaneRef.current = true
                          setMinSwimlaneEvents(n)
                        }}
                        className={cn(
                          "rounded-md px-1.5 py-0.5 text-[10px] transition border",
                          minSwimlaneEvents === n
                            ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                            : "border-stone-200 text-stone-500 hover:bg-stone-50",
                        )}
                      >
                        {n}
                      </button>
                    ))}
                  </div>
                </div>

                <p className="text-[10px] text-stone-400 mb-2">
                  <b className="font-display text-xs text-stone-700">{filteredPersons.length}</b> / {totalPersons} 人物
                </p>

                <div className="space-y-0.5">
                  {filteredPersons.map((person) => (
                    <button
                      key={person}
                      className={cn(
                        "w-full text-left text-xs px-2.5 py-1.5 rounded-lg hover:bg-emerald-50/40 transition-colors flex items-center justify-between",
                        selectedPersons.includes(person) && "bg-emerald-50/70 text-emerald-800 font-medium",
                      )}
                      onClick={() => togglePerson(person)}
                    >
                      <span>{person}</span>
                      <span className="text-stone-400 tabular-nums">
                        {swimlanes[person]?.length ?? 0}
                      </span>
                    </button>
                  ))}
                </div>

                {selectedPersons.length > 0 && (
                  <button
                    className="mt-2 w-full rounded-lg border border-stone-200 px-2 py-1 text-[11px] text-stone-500 transition hover:bg-stone-50 hover:text-stone-800"
                    onClick={() => setSelectedPersons([])}
                  >
                    清除筛选
                  </button>
                )}
              </div>
            </div>
          )}
        </div>}

        {novelId && <EntityCardDrawer novelId={novelId} />}
      </div>
    </VisualizationLayout>
  )
}

/** 时钟图标（空状态用，内联避免额外 import） */
function ClockIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <circle cx="12" cy="12" r="10" />
      <polyline points="12 6 12 12 16 14" />
    </svg>
  )
}
