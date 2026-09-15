import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import {
  ChevronDown,
  ChevronRight,
  Download,
  Loader2,
  Lock,
  Map as MapIcon,
  Network,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  Route,
  Rows3,
  Search,
} from "lucide-react"
import {
  fetchEncyclopediaEntries,
  fetchMapData,
  saveLocationOverride,
  saveGeoLocationOverride,
  rebuildHierarchy,
  spatialCompletion,
} from "../api/client"
import type {
  MapData,
  MapLayerInfo,
  MapLocation,
} from "../api/types"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useEntityCardStore } from "../stores/entityCardStore"
import { useVisualizationFocusStore } from "../stores/visualizationFocusStore"
import { NovelMap, type NovelMapHandle } from "../components/visualization/NovelMap"
import { GeoMap } from "../components/visualization/GeoMap"
import { MapLayerTabs } from "../components/visualization/MapLayerTabs"
import { MapQualityPanel } from "../components/visualization/MapQualityPanel"
import { EntityCardDrawer } from "../components/entity-cards/EntityCardDrawer"
import { WorldStructureEditor } from "../components/visualization/WorldStructureEditor"
import { TIER_LABELS } from "../components/visualization/worldStructureEditor/constants"
import { mapDecor } from "../lib/mapDecor"
import { recordTabVisit } from "../lib/tabTracking"
import { trackEvent } from "../lib/tracker"
import { errorMessage } from "../../lib/errors"
import { cn } from "../lib/utils"
import { exportMapToPng } from "./mapPage/exportMap"
import { MapLegend } from "./mapPage/legend"
import { RebuildProgressDialog } from "./mapPage/RebuildProgressDialog"

/**
 * 世界工作台（v2）。
 *
 * 左：地点层级树 + 层级分类筛选（chips 过滤树与列表）
 *     轨迹视图下切换为人物列表（导航主体从「地点」变为「人」）
 * 中：地图（复用 NovelMap）/ 列表 / 轨迹 三视图 + 章节范围下拉（同一张地图，
 *     章节是过滤器，不做 N 张并列章节地图）
 * 右：选中地点详情，只回答两个问题——
 *     ① 这个地方的情况（层级/所属/百科）
 *     ② 这里发生过什么（geography_context：location 类=地点描写、spatial 类=空间描写）
 *     轨迹视图下切换为「当前站 + 逐站时间线」
 *
 * 取数纪律（2026-09-13 性能修复）：
 * - 百科条目按书取一次，不随章节范围重拉；
 * - 地图按 [书, 章节] 单独取，换范围时旧图保持显示（stale-while-revalidate），
 *   只在地图角落转小圈，绝不整页重挂载；
 * - 同一 [起,止] 范围去重：首屏「无参全量 → store 吸附」不触发第二次请求。
 *
 * 2026-09-15：地图页（MapPage，原 /map）全线并入本页，导航「地图」项与 /map 路由下线。
 * 接手的能力：智能重绘 / 层级对比 / 导出 PNG / 图层切换 / 地图质检 / 冲突标记 /
 * 提及筛选 / 编辑模式与 override 保存 / 编辑世界 / 实体卡片 / GeoMap / 时间线联动。
 * 原「待接：编辑模式（override 沙盒）、诊断抽屉、智能重绘」中的编辑模式与智能重绘已完成；
 * **诊断抽屉仍未接**（无对应组件，属未实现功能，而非漏接线）。
 * 「我的修正」列表不在此页 —— 它在百科页（components/shared/MyEditsPanel）。
 */
type ViewMode = "map" | "list" | "trajectory"

/** 轨迹播放速度：毫秒/站 */
const SPEED_OPTIONS = [
  { ms: 1200, label: "×0.5" },
  { ms: 800, label: "×1" },
  { ms: 400, label: "×2" },
] as const

/** 地图上默认折叠到父节点的小层级（与 MapPage 保持一致，避免点太密） */
const COLLAPSED_TIERS = new Set(["site", "building"])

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
    setRange, setAnalyzedRange, resetForNovel,
  } = useChapterRangeStore()

  const [mapData, setMapData] = useState<MapData | null>(null)
  const [entries, setEntries] = useState<EntryLite[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  /** 换章节时的软加载：旧图保持显示，仅地图角落转圈 */
  const [mapRefreshing, setMapRefreshing] = useState(false)
  const [view, setView] = useState<ViewMode>("map")
  /**
   * 首屏加载文案分两段（2026-09-15 从 MapPage 接回）。
   * 诚实说明：首屏只有**一个**请求，所以这不是真实进度，而是「等了多久」的提示 ——
   * 超过 800ms 才切到第二段，避免一闪而过；第二段只在慢加载时出现，用来解释为什么慢。
   */
  const [loadStage, setLoadStage] = useState<"fetch" | "aggregate">("fetch")
  const [search, setSearch] = useState("")
  const [tierFilter, setTierFilter] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  // ── 人物轨迹（2026-09-15 从 MapPage 接入）──
  const [selectedPerson, setSelectedPerson] = useState<string | null>(null)
  const [playing, setPlaying] = useState(false)
  const [playIndex, setPlayIndex] = useState(0)
  const [playSpeed, setPlaySpeed] = useState(800) // ms/站：1200 慢 / 800 常速 / 400 快
  const playTimer = useRef<ReturnType<typeof setInterval> | null>(null)

  // ── 地图工具（2026-09-15 从 MapPage 接入）──
  const openEntityCard = useEntityCardStore((s) => s.openCard)

  /** 图层切换 */
  const [layers, setLayers] = useState<MapLayerInfo[]>([])
  const [activeLayerId, setActiveLayerId] = useState("overworld")

  /** 世界结构编辑器 / 拖拽编辑模式 */
  const [editorOpen, setEditorOpen] = useState(false)
  const [editMode, setEditMode] = useState(false)
  const [editingLocation, setEditingLocation] = useState<string | null>(null)
  const [reloadTrigger, setReloadTrigger] = useState(0)

  /** 图例 / 冲突标记 */
  const [legendOpen, setLegendOpen] = useState(false)
  const [showConflicts, setShowConflicts] = useState(false)

  /** 提及次数筛选 + 小层级（site/building）折叠：只用在地图上，避免点太密 */
  const [minMentions, setMinMentions] = useState(1)
  const [debouncedMinMentions, setDebouncedMinMentions] = useState(1)
  const [maxMentionCount, setMaxMentionCount] = useState(1)
  const [tierExpandedParents, setTierExpandedParents] = useState<Set<string>>(new Set())

  /** 跨模块定位（时间线 → 地图 fly-to） */
  const storeFocusLoc = useVisualizationFocusStore((s) => s.focusLocation)
  const storeFocusSource = useVisualizationFocusStore((s) => s.source)
  const setStoreFocusLoc = useVisualizationFocusStore((s) => s.setFocusLocation)
  const [focusLocation, setFocusLocationLocal] = useState<string | null>(null)

  /**
   * 智能重绘。
   * 注意：v2 端点（/rebuild-hierarchy-v2）**算完直接 apply**，不返回「待确认变更」。
   * 这里曾有一个 HierarchyChangesDialog 确认框，是 v1 时代的产物 —— v1 会先把
   * 变更建议发给前端、由用户勾选后才 applyHierarchyChanges。v1 端点已下线，
   * 该对话框因此永远弹不出来（rebuildResult 恒为 null），已于 2026-09-15 删除。
   * 过程可见性由 RebuildProgressDialog 的实时日志 + 后端版本历史提供。
   */
  const [rebuilding, setRebuilding] = useState(false)
  const [rebuildProgress, setRebuildProgress] = useState("")
  const [rebuildLogs, setRebuildLogs] = useState<string[]>([])
  const rebuildLogsEndRef = useRef<HTMLDivElement>(null)

  /** 导出全图 */
  const [exporting, setExporting] = useState(false)
  const [exportProgress, setExportProgress] = useState("")

  const [toast, setToast] = useState<string | null>(null)

  const mapHandle = useRef<NovelMapHandle>(null)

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
    // 非地上层按图层取数（与 MapPage 一致：overworld 不带 layer 参数）
    const layerParam = activeLayerId !== "overworld" ? activeLayerId : undefined
    const req = hasExplicit
      ? fetchMapData(novelId, chapterStart, chapterEnd, layerParam)
      : fetchMapData(novelId, undefined, undefined, layerParam)
    req.then((data) => {
      if (cancelled) return
      setMapData(data)
      allLocsRef.current = new Map([
        ...allLocsRef.current,
        ...data.locations.map((l) => [l.name, l] as const),
      ])
      if (data.world_structure?.layers) setLayers(data.world_structure.layers)
      if (data.analyzed_range && data.analyzed_range[0] > 0) {
        setAnalyzedRange(data.analyzed_range[0], data.analyzed_range[1])
        lastRangeRef.current = hasExplicit
          ? { s: chapterStart, e: chapterEnd }
          : { s: data.analyzed_range[0], e: data.analyzed_range[1] }
      }
      // 点太多时自动抬一档提及门槛（沿用 MapPage 的启发式）
      const layoutNames = new Set((data.layout ?? []).map((li) => li.name))
      const layerLocs = layoutNames.size > 0
        ? data.locations.filter((l) => layoutNames.has(l.name))
        : data.locations
      const suggested = layerLocs.length > 300 ? 3 : layerLocs.length > 150 ? 2 : 1
      setMinMentions(suggested)
      setDebouncedMinMentions(suggested)
      setMaxMentionCount(Math.max(1, ...layerLocs.map((l) => l.mention_count)))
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
  }, [novelId, chapterStart, chapterEnd, activeLayerId, reloadTrigger, setAnalyzedRange])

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

  // ── 埋点（2026-09-15：MapPage 下线后迁到此处，否则 view_map 断流）──
  // 每次进入世界工作台最多上报一次：地图是默认视图，若按「切到 map 就上报」计数，
  // 列表↔地图来回切会把它刷成噪声。
  const mapTrackedRef = useRef(false)
  useEffect(() => {
    if (view !== "map" || mapTrackedRef.current) return
    mapTrackedRef.current = true
    recordTabVisit("map")
    trackEvent("view_map")
  }, [view])

  // 首屏加载文案：超 800ms 才切第二段（快加载时不该闪一下）
  useEffect(() => {
    if (!initialLoading) return
    setLoadStage("fetch")
    const t = setTimeout(() => setLoadStage("aggregate"), 800)
    return () => clearTimeout(t)
  }, [initialLoading])

  const locs = mapData?.locations ?? []

  // ── 轨迹派生（2026-09-15 移植自 MapPage）──
  const trajectories = useMemo(() => mapData?.trajectories ?? {}, [mapData])
  /** 人物按轨迹长度排序：走得越多的排前面 */
  const personList = useMemo(
    () => Object.keys(trajectories).sort((a, b) => (trajectories[b]?.length ?? 0) - (trajectories[a]?.length ?? 0)),
    [trajectories],
  )
  const selectedTrajectory = useMemo(
    () => (selectedPerson ? trajectories[selectedPerson] ?? [] : []),
    [selectedPerson, trajectories],
  )
  /** 已走过的轨迹点（未播放时给全量，便于静态查看整条路线） */
  const visibleTrajectory = useMemo(() => {
    if (!playing && playIndex === 0) return selectedTrajectory
    return selectedTrajectory.slice(0, playIndex + 1)
  }, [selectedTrajectory, playing, playIndex])
  const currentLocation = useMemo(() => {
    if (visibleTrajectory.length === 0) return null
    return visibleTrajectory[visibleTrajectory.length - 1].location
  }, [visibleTrajectory])
  /** 每站停留次数（地图上点的大小据此区分） */
  const stayDurations = useMemo(() => {
    const d = new Map<string, number>()
    for (const t of selectedTrajectory) d.set(t.location, (d.get(t.location) ?? 0) + 1)
    return d
  }, [selectedTrajectory])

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
   * text 是原文里支撑这条空间关系的叙述证据。此前被 `type === "location"`
   * 的过滤整类丢弃，这里按「源或目标是当前地点」取回。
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

  // ── 轨迹播放控制（移植自 MapPage）──
  const stopPlay = useCallback(() => {
    setPlaying(false)
    if (playTimer.current) {
      clearInterval(playTimer.current)
      playTimer.current = null
    }
  }, [])

  const startPlay = useCallback(() => {
    if (selectedTrajectory.length === 0) return
    setPlayIndex(0)
    setPlaying(true)
  }, [selectedTrajectory])

  useEffect(() => {
    if (!playing) return
    playTimer.current = setInterval(() => {
      setPlayIndex((prev) => {
        if (prev >= selectedTrajectory.length - 1) {
          setPlaying(false)
          return prev
        }
        return prev + 1
      })
    }, playSpeed)
    return () => {
      if (playTimer.current) clearInterval(playTimer.current)
    }
  }, [playing, selectedTrajectory.length, playSpeed])

  // 换人 → 停止并回到起点
  useEffect(() => {
    stopPlay()
    setPlayIndex(0)
  }, [selectedPerson, stopPlay])

  // 离开轨迹视图 → 停止播放（组件仍在，避免后台空转）
  useEffect(() => {
    if (view !== "trajectory") stopPlay()
  }, [view, stopPlay])

  // ── 地图工具相关副作用（2026-09-15 随工具一起从 MapPage 接入）──
  // 键盘 E 切换拖拽编辑模式
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "e" && !e.ctrlKey && !e.metaKey && !e.altKey
        && !(e.target instanceof HTMLInputElement)
        && !(e.target instanceof HTMLTextAreaElement)
        && !(e.target instanceof HTMLSelectElement)) {
        setEditMode((prev) => !prev)
      }
    }
    window.addEventListener("keydown", handler)
    return () => window.removeEventListener("keydown", handler)
  }, [])

  // 提及次数筛选防抖（150ms）
  useEffect(() => {
    const t = setTimeout(() => setDebouncedMinMentions(minMentions), 150)
    return () => clearTimeout(t)
  }, [minMentions])

  // 重绘日志自动滚到底
  useEffect(() => {
    rebuildLogsEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [rebuildLogs])

  // 时间线发来的定位：等地图 SVG 初始化完再 fly-to
  useEffect(() => {
    if (storeFocusLoc && storeFocusSource === "timeline" && mapData) {
      const timer = setTimeout(() => setFocusLocationLocal(storeFocusLoc), 500)
      return () => clearTimeout(timer)
    }
  }, [storeFocusLoc, storeFocusSource, mapData])

  const setFocusLocation = useCallback((name: string | null) => {
    setFocusLocationLocal(name)
    setStoreFocusLoc(name, "map")
  }, [setStoreFocusLoc])

  const toggle = (name: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name); else next.add(name)
      return next
    })
  }

  // ── 地图派生（2026-09-15 从 MapPage 接入）──
  const activeLayerType = useMemo(
    () => layers.find((l) => l.layer_id === activeLayerId)?.layer_type ?? "overworld",
    [layers, activeLayerId],
  )
  const conflictCount = useMemo(() => {
    const cs = mapData?.location_conflicts
    if (!cs?.length) return 0
    return new Set(cs.map((c) => c.entity)).size
  }, [mapData?.location_conflicts])
  const usedIcons = useMemo(() => new Set(locs.map((l) => l.icon ?? "generic")), [locs])

  /** 地图专用过滤：提及次数 → 小层级折叠。层级树与列表不受影响 */
  const { mapLocs, collapsedChildCount } = useMemo(() => {
    const afterMention = debouncedMinMentions <= 1
      ? locs
      : locs.filter((l) => l.mention_count >= debouncedMinMentions)
    const skipCollapse = afterMention.length <= 100
    const result: MapLocation[] = []
    const childCount = new Map<string, number>()
    for (const loc of afterMention) {
      const tier = loc.tier ?? "city"
      const isCoreLandmark = loc.mention_count >= 8
      if (!skipCollapse && !isCoreLandmark && COLLAPSED_TIERS.has(tier)
        && loc.parent && !tierExpandedParents.has(loc.parent)) {
        childCount.set(loc.parent, (childCount.get(loc.parent) ?? 0) + 1)
      } else {
        result.push(loc)
      }
    }
    return { mapLocs: result, collapsedChildCount: childCount }
  }, [locs, debouncedMinMentions, tierExpandedParents])

  const mapLayout = useMemo(() => {
    const nameSet = new Set(mapLocs.map((l) => l.name))
    return (mapData?.layout ?? []).filter((item) => item.is_portal || nameSet.has(item.name))
  }, [mapData?.layout, mapLocs])

  // ── 地图 handlers ──
  const handleLayerChange = useCallback((layerId: string) => {
    setActiveLayerId(layerId)
    setSelectedPerson(null)
  }, [])
  const handlePortalClick = useCallback((targetLayerId: string) => {
    setActiveLayerId(targetLayerId)
    setSelectedPerson(null)
  }, [])

  const handleExpandAllTiers = useCallback(() => {
    const parents = new Set<string>()
    for (const loc of locs) if (loc.parent) parents.add(loc.parent)
    setTierExpandedParents(parents)
  }, [locs])
  const handleCollapseAllTiers = useCallback(() => setTierExpandedParents(new Set()), [])
  const handleToggleExpandTier = useCallback((parentName: string) => {
    setTierExpandedParents((prev) => {
      const next = new Set(prev)
      if (next.has(parentName)) next.delete(parentName)
      else next.add(parentName)
      return next
    })
  }, [])

  const handleDragEnd = useCallback((name: string, x: number, y: number) => {
    if (!novelId) return
    saveLocationOverride(novelId, name, x, y).then(() => {
      setToast("位置已保存，下次刷新地图将以此为锚定")
      setTimeout(() => setToast(null), 3000)
    })
  }, [novelId])

  const handleEditLocation = useCallback((name: string) => {
    setEditingLocation(name)
    setFocusLocation(null)
  }, [setFocusLocation])

  const handleEditDragEnd = useCallback((name: string, lat: number, lng: number) => {
    if (!novelId) return
    saveGeoLocationOverride(novelId, name, lat, lng).then(() => {
      setToast(`「${name}」位置已更新`)
      setTimeout(() => setToast(null), 3000)
      setMapData((prev) => prev?.geo_coords
        ? { ...prev, geo_coords: { ...prev.geo_coords, [name]: { lat, lng } } }
        : prev)
    })
    setEditingLocation(null)
  }, [novelId])

  const handleEditCancel = useCallback(() => setEditingLocation(null), [])

  const handleExport = useCallback(async () => {
    const svgEl = mapHandle.current?.getSvgElement()
    if (!svgEl || exporting) return
    setExporting(true)
    setExportProgress("准备中...")
    try {
      await exportMapToPng(svgEl, {
        onProgress: setExportProgress,
        onSuccess: () => {
          setExporting(false); setExportProgress("")
          setToast("地图已导出"); setTimeout(() => setToast(null), 3000)
        },
        onError: () => {
          setExporting(false); setExportProgress("")
          setToast("导出失败"); setTimeout(() => setToast(null), 4000)
        },
      })
    } catch {
      setExporting(false); setExportProgress("")
      setToast("导出失败"); setTimeout(() => setToast(null), 4000)
    }
  }, [exporting])

  /** 智能重绘：层级优化 → 空间补全 → 重载地图 */
  const handleRebuild = useCallback(async () => {
    if (!novelId || rebuilding) return
    setRebuilding(true)
    setRebuildLogs([])
    const addLog = (msg: string) => {
      setRebuildProgress(msg)
      setRebuildLogs((prev) => [...prev, `${new Date().toLocaleTimeString()} ${msg}`])
    }
    try {
      addLog("开始智能重绘...")
      addLog("步骤 1/3：层级优化 (Edmonds 增量修复)")
      await rebuildHierarchy(novelId, (msg) => addLog(`  ${msg}`))
      addLog("[完成] 层级优化")
      addLog("步骤 2/3：空间关系补全")
      const compRes = await spatialCompletion(novelId, (msg) => addLog(`  ${msg}`))
      addLog(`[完成] 补全 ${compRes.relations_added} 条空间关系`)
      addLog("步骤 3/3：重新加载地图...")
      setReloadTrigger((t) => t + 1)
      addLog("[完成] 智能重绘")
      setTimeout(() => { setRebuilding(false); setRebuildProgress("") }, 2000)
    } catch (e) {
      addLog(`[失败] ${errorMessage(e, "未知错误")}`)
      setTimeout(() => { setRebuilding(false); setRebuildProgress("") }, 4000)
    }
  }, [novelId, rebuilding])

  if (initialLoading) {
    return (
      <div
        className="flex h-64 flex-col items-center justify-center gap-2.5 text-stone-400"
        role="status"
        aria-live="polite"
      >
        <Loader2 className="animate-spin" />
        <p className="text-sm">
          {loadStage === "fetch" ? "加载地图数据…" : "聚合地点与轨迹…"}
        </p>
        {loadStage === "aggregate" && (
          <p className="text-[11px] text-stone-400">
            首次打开需生成地形与层级布局，可能要几秒
          </p>
        )}
      </div>
    )
  }
  if (initialError || !mapData) {
    return (
      <div className="flex h-64 flex-col items-center justify-center gap-1.5 text-sm text-stone-400">
        <p>{initialError ?? "暂无数据"}</p>
        <p className="text-[11px]">完成章节分析后，地点与轨迹会在这里生成地图</p>
      </div>
    )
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
          <button
            role="tab"
            aria-selected={view === "trajectory"}
            className={cn("wb-tab", view === "trajectory" && "on")}
            onClick={() => setView("trajectory")}
            title="人物轨迹：某人按章节顺序走过的地方"
          >
            <Route size={12} /> 轨迹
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

        {/* 地图操作组（2026-09-15 从 MapPage 接入）*/}
        <div className="flex shrink-0 items-center gap-1.5">
          <button
            onClick={handleRebuild}
            disabled={rebuilding}
            title="层级优化 + 空间关系补全"
            className={cn(
              "flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-[11px] text-stone-600 transition hover:border-[var(--c-brand)] hover:text-emerald-700",
              rebuilding && "cursor-not-allowed opacity-60",
            )}
          >
            <RefreshCw size={12} className={cn(rebuilding && "animate-spin")} />
            {rebuilding ? "重绘中…" : "智能重绘"}
          </button>
          <button
            onClick={() => setEditMode((v) => !v)}
            title="拖拽调整地点位置（快捷键 E）"
            className={cn(
              "flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 py-1.5 text-[11px] transition",
              editMode
                ? "border-amber-400 bg-amber-50 text-amber-700"
                : "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-600 hover:text-stone-900",
            )}
          >
            {editMode ? <Pencil size={12} /> : <Lock size={12} />}
            {editMode ? "编辑中" : "锁定"}
          </button>
          <button
            onClick={() => setEditorOpen(true)}
            className="flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-[11px] text-stone-600 transition hover:border-[var(--c-brand)] hover:text-emerald-700"
          >
            <MapIcon size={12} /> 编辑世界
          </button>
        </div>
      </header>

      {/* 图层切换（多图层世界观才有内容）*/}
      {layers.length > 1 && (
        <MapLayerTabs
          layers={layers}
          activeLayerId={activeLayerId}
          onLayerChange={handleLayerChange}
        />
      )}

      <div className="grid min-h-0 flex-1 grid-cols-[240px_minmax(0,1fr)_300px] gap-3">
        {/* ═══ 左：层级树 ═══ */}
        <nav
          className="wb-card flex min-h-0 flex-col overflow-hidden"
          aria-label={view === "trajectory" ? "人物列表" : "地点层级树"}
        >
          {view === "trajectory" ? (
            <>
              <p className="wb-flabel shrink-0 px-2 pb-1.5">
                人物<span className="ml-1 text-stone-400">按轨迹长度</span>
              </p>
              <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
                {personList.length === 0 ? (
                  <p className="px-2 py-3 text-xs text-stone-400">本书暂无人物轨迹数据。</p>
                ) : (
                  personList.map((p) => {
                    const on = selectedPerson === p
                    return (
                      <button
                        key={p}
                        onClick={() => setSelectedPerson(on ? null : p)}
                        className={cn(
                          "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] transition",
                          on
                            ? "bg-[var(--c-brand-faint)] font-semibold text-emerald-800"
                            : "text-stone-700 hover:bg-[var(--c-surface-soft)]",
                        )}
                      >
                        <span className="truncate">{p}</span>
                        <span
                          className={cn(
                            "ml-auto shrink-0 text-[11px] tabular-nums",
                            on ? "text-emerald-700" : "text-stone-400",
                          )}
                        >
                          {trajectories[p]?.length ?? 0} 站
                        </span>
                      </button>
                    )
                  })
                )}
              </div>
              <p className="shrink-0 border-t border-[var(--c-border)] px-2 py-2 text-[11px] leading-relaxed text-stone-400">
                轨迹视图下导航主体是「人」而非「地点」，播放控制在地图底部。
              </p>
            </>
          ) : (
            <>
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
            </>
          )}
        </nav>

        {/* ═══ 中：主视图 ═══ */}
        <main className="wb-card relative min-h-0 overflow-hidden">
          {view !== "list" ? (
            <div className="relative h-full w-full">
              {mapData.layout_mode === "geographic" && mapData.geo_coords && activeLayerId === "overworld" ? (
                <GeoMap
                  locations={mapLocs}
                  geoCoords={mapData.geo_coords}
                  trajectoryPoints={visibleTrajectory}
                  currentLocation={currentLocation}
                  focusLocation={focusLocation}
                  editingLocation={editingLocation}
                  onLocationClick={(name) => setSelected(name)}
                  onEditLocation={handleEditLocation}
                  onEditDragEnd={handleEditDragEnd}
                  onEditCancel={handleEditCancel}
                />
              ) : (
                <NovelMap
                  ref={mapHandle}
                  locations={mapLocs}
                  layout={mapLayout}
                  allLocations={mapData.locations}
                  allLayout={mapData.layout}
                  layoutMode={mapData.layout_mode}
                  layerType={activeLayerType}
                  terrainUrl={mapData.terrain_url}
                  decor={mapDecor(mapData)}
                  rivers={mapData.rivers}
                  roads={mapData.roads}
                  landmasses={mapData.landmasses}
                  shelves={mapData.shelves}
                  visibleLocationNames={new Set(mapLayout.map((li) => li.name))}
                  revealedLocationNames={
                    mapData.revealed_location_names?.length
                      ? new Set(mapData.revealed_location_names)
                      : undefined
                  }
                  regionBoundaries={mapData.region_boundaries}
                  portals={mapData.portals}
                  canvasSize={mapData.canvas_size}
                  spatialScale={mapData.spatial_scale}
                  focusLocation={focusLocation}
                  locationConflicts={showConflicts ? mapData.location_conflicts : undefined}
                  collapsedChildCount={collapsedChildCount}
                  spaceTheme={mapData.space_theme}
                  editMode={editMode}
                  onLocationClick={(name) => setSelected(name)}
                  onLocationDragEnd={handleDragEnd}
                  onPortalClick={handlePortalClick}
                  onToggleExpand={handleToggleExpandTier}
                  trajectoryPoints={view === "trajectory" ? visibleTrajectory : undefined}
                  allTrajectoryPoints={view === "trajectory" ? selectedTrajectory : undefined}
                  currentLocation={view === "trajectory" ? currentLocation : null}
                  stayDurations={view === "trajectory" ? stayDurations : undefined}
                  playing={playing}
                  playIndex={playIndex}
                />
              )}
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
              {/* 无地点时的空态（2026-09-15 从 MapPage 补回：原实现漏搬，地图会是一片空白且无解释） */}
              {view !== "trajectory" && mapLocs.length === 0 && !mapRefreshing && (
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-3">
                  <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
                    <MapIcon size={22} strokeWidth={1.5} className="text-stone-300" />
                  </div>
                  <p className="text-xs text-stone-500">完成章节分析后，地点会在这里生成地图</p>
                </div>
              )}

              {/* 空间约束不足提示：解释「为什么是树状布局而不是地理布局」 */}
              {view !== "trajectory" && mapData.layout_mode === "hierarchy" && mapLocs.length > 0 && (
                <div className="absolute top-3 left-1/2 z-10 -translate-x-1/2 rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-xs text-amber-700 shadow-sm">
                  空间约束不足，使用层级布局
                </div>
              )}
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

              {/* 左下控制栈（2026-09-15 从 MapPage 接入）*/}
              <div className="absolute bottom-3 left-3 z-10 flex flex-col items-start gap-1.5">
                {mapData.layout_mode !== "geographic" && (
                  <MapQualityPanel qualityMetrics={mapData.quality_metrics} />
                )}

                {maxMentionCount > 1 && (
                  <div className="w-44 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]/95 px-2.5 py-2">
                    <div className="mb-1 flex items-center justify-between">
                      <label className="text-[11px] text-stone-500">最少提及: {minMentions}</label>
                      <span className="text-[10px] text-stone-400">
                        {mapLocs.length} / {locs.length}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={1}
                      max={Math.min(maxMentionCount, 30)}
                      value={minMentions}
                      onChange={(e) => setMinMentions(Number(e.target.value))}
                      aria-label="最少提及次数"
                      className="h-1 w-full accent-emerald-500"
                    />
                  </div>
                )}

                {collapsedChildCount.size > 0 && (
                  <button
                    onClick={tierExpandedParents.size > 0 ? handleCollapseAllTiers : handleExpandAllTiers}
                    className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]/95 px-2.5 py-1.5 text-[11px] text-stone-500 transition-colors hover:text-stone-800"
                  >
                    {tierExpandedParents.size > 0 ? "全部折叠" : "全部展开"}
                  </button>
                )}

                {conflictCount > 0 && mapData.layout_mode !== "geographic" && (
                  <button
                    onClick={() => setShowConflicts((v) => !v)}
                    className={cn(
                      "flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-[11px] transition-colors",
                      showConflicts
                        ? "border-red-300 bg-red-50 text-red-700"
                        : "border-[var(--c-border)] bg-[var(--c-surface)]/95 text-stone-500 hover:text-stone-800",
                    )}
                  >
                    <span className={cn("inline-block size-2 rounded-full", showConflicts ? "bg-red-500" : "bg-stone-300")} />
                    冲突 {conflictCount}
                  </button>
                )}

                {mapData.layout_mode !== "geographic" && (
                  <button
                    onClick={handleExport}
                    disabled={exporting}
                    className={cn(
                      "flex items-center gap-1.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]/95 px-2.5 py-1.5 text-[11px] text-stone-500 transition-colors hover:text-stone-800",
                      exporting && "cursor-not-allowed opacity-60",
                    )}
                  >
                    {exporting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                    {exporting ? exportProgress || "导出中..." : "导出全图"}
                  </button>
                )}

                {mapData.layout_mode !== "geographic" && (
                  <MapLegend
                    open={legendOpen}
                    usedIcons={usedIcons}
                    onToggle={() => setLegendOpen((v) => !v)}
                  />
                )}
              </div>

              {/* 轻提示 */}
              {toast && (
                <div className="absolute right-3 top-14 z-20 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 text-xs shadow-md">
                  {toast}
                </div>
              )}

              {/* 智能重绘的详细进度 */}
              <RebuildProgressDialog
                rebuilding={rebuilding}
                progress={rebuildProgress}
                logs={rebuildLogs}
                logsEndRef={rebuildLogsEndRef}
              />

              {/* 轨迹播放条：导航主体是「人」，控件贴在地图下沿 */}
              {view === "trajectory" && (
                selectedTrajectory.length === 0 ? (
                  <div className="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-stone-800/90 px-4 py-1.5 text-[12px] text-stone-200 shadow-lg">
                    从左侧选一个人物，看 ta 走过哪些地方
                  </div>
                ) : (
                  <div className="absolute bottom-4 left-1/2 flex -translate-x-1/2 items-center gap-3 whitespace-nowrap rounded-full bg-stone-800/95 px-4 py-1.5 text-[12px] text-stone-100 shadow-lg">
                    <button
                      onClick={playing ? stopPlay : startPlay}
                      className="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 transition hover:bg-white/10"
                    >
                      {playing ? <Pause size={12} /> : <Play size={12} />}
                      {playing ? "停止" : "播放"}
                    </button>
                    <input
                      type="range"
                      min={0}
                      max={Math.max(0, selectedTrajectory.length - 1)}
                      value={playIndex}
                      onChange={(e) => { stopPlay(); setPlayIndex(Number(e.target.value)) }}
                      aria-label="轨迹进度"
                      className="w-44 shrink-0 accent-emerald-500"
                    />
                    <span className="shrink-0 tabular-nums text-stone-400">
                      第 {playIndex + 1} / {selectedTrajectory.length} 站
                    </span>
                    <span className="flex shrink-0 overflow-hidden rounded-md border border-white/20">
                      {SPEED_OPTIONS.map((s) => (
                        <button
                          key={s.ms}
                          onClick={() => setPlaySpeed(s.ms)}
                          className={cn(
                            "px-1.5 py-0.5 text-[10px] transition",
                            playSpeed === s.ms ? "bg-emerald-600 text-white" : "hover:bg-white/10",
                          )}
                        >
                          {s.label}
                        </button>
                      ))}
                    </span>
                  </div>
                )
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
        <aside
          className="wb-card wb-card--scroll min-h-0 px-4 py-3.5"
          aria-label={view === "trajectory" ? "轨迹详情" : "地点详情"}
        >
          {view === "trajectory" ? (
            selectedPerson && selectedTrajectory.length > 0 ? (
              <>
                <div className="flex items-center gap-2">
                  <h2 className="font-display text-[17px] font-bold text-stone-900">
                    {selectedTrajectory[playIndex]?.location ?? selectedTrajectory[0].location}
                  </h2>
                  <span className="rounded-full bg-[var(--c-brand-faint)] px-2 py-0.5 text-[11px] text-emerald-700">
                    第 {playIndex + 1} 站
                  </span>
                </div>
                <p className="mt-1 text-xs text-stone-400">
                  {selectedPerson} · 共 {selectedTrajectory.length} 站
                </p>

                <p className="wb-flabel mt-4">逐站</p>
                <ol className="mt-1.5">
                  {selectedTrajectory.map((pt, i) => {
                    const on = i === playIndex
                    const done = i < playIndex
                    return (
                      <li key={`${i}-${pt.chapter}-${pt.location}`}>
                        <button
                          onClick={() => { stopPlay(); setPlayIndex(i) }}
                          className={cn(
                            "flex w-full items-start gap-2 rounded-md px-1 py-1 text-left text-xs leading-relaxed transition",
                            on ? "bg-[var(--c-brand-faint)]" : "hover:bg-[var(--c-surface-soft)]",
                            !on && !done && "opacity-55",
                          )}
                        >
                          <span
                            className={cn(
                              "mt-1 h-2 w-2 shrink-0 rounded-full",
                              on ? "bg-amber-500 ring-2 ring-amber-200" : done ? "bg-[var(--c-brand)]" : "bg-stone-300",
                            )}
                          />
                          <span className="min-w-0 flex-1">
                            <span className={cn("text-stone-800", on && "font-semibold text-emerald-800")}>
                              {pt.location}
                            </span>
                            <span className="ml-1.5 font-mono text-[11px] text-stone-400">Ch.{pt.chapter}</span>
                          </span>
                        </button>
                      </li>
                    )
                  })}
                </ol>
              </>
            ) : (
              <p className="text-xs leading-relaxed text-stone-400">
                {personList.length === 0
                  ? "本书暂无人物轨迹数据。"
                  : "从左侧选一个人物，这里会显示 ta 的逐站路线。"}
              </p>
            )
          ) : selectedLoc ? (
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
              在地图、列表或层级树中选择一个地点，这里会显示它的情况与发生过的事。
            </p>
          )}
        </aside>
      </div>

      {/* 实体卡片 / 世界结构编辑器 / 层级变更对比（2026-09-15 从 MapPage 接入）*/}
      {novelId && <EntityCardDrawer novelId={novelId} />}
      {novelId && (
        <WorldStructureEditor
          novelId={novelId}
          open={editorOpen}
          onClose={() => setEditorOpen(false)}
          onStructureChanged={() => setReloadTrigger((n) => n + 1)}
        />
      )}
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
