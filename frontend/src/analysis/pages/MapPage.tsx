import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import { fetchMapData, saveLocationOverride, saveGeoLocationOverride, rebuildHierarchy, applyHierarchyChanges, spatialCompletion } from "@/api/client"
import type { MapData, MapLayerInfo, HierarchyRebuildResult } from "@/api/types"
import { useChapterRangeStore } from "@/stores/chapterRangeStore"
import { useEntityCardStore } from "@/stores/entityCardStore"
import { useVisualizationFocusStore } from "@/stores/visualizationFocusStore"
import { VisualizationLayout } from "@/components/visualization/VisualizationLayout"
import { NovelMap, type NovelMapHandle } from "@/components/visualization/NovelMap"
// import { NovelMapGL } from "@/components/visualization/NovelMapGL"  // WebGL renderer — hidden until stable
import { GeoMap } from "@/components/visualization/GeoMap"
import { MapLayerTabs } from "@/components/visualization/MapLayerTabs"
import { GeographyPanel } from "@/components/visualization/GeographyPanel"
import { MapQualityPanel } from "@/components/visualization/MapQualityPanel"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { WorldStructureEditor } from "@/components/visualization/WorldStructureEditor"
import { Button } from "@/components/ui/button"
import { Download, Loader2, Lock, Pencil, RefreshCw, Map as MapIcon } from "lucide-react"
import { cn } from "@/lib/utils"
import { mapDecor } from "../lib/mapDecor"
import { trackEvent } from "@/lib/tracker"
import { recordTabVisit } from "@/lib/tabTracking"
import { exportMapToPng } from "./mapPage/exportMap"
import { MapLegend } from "./mapPage/legend"
import { TrajectoryPanel } from "./mapPage/TrajectoryPanel"
import { RebuildProgressDialog } from "./mapPage/RebuildProgressDialog"
import { HierarchyChangesDialog } from "./mapPage/HierarchyChangesDialog"
import { errorMessage } from "../../lib/errors";

export default function MapPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const { chapterStart, chapterEnd, setAnalyzedRange } = useChapterRangeStore()
  const openEntityCard = useEntityCardStore((s) => s.openCard)

  const [mapData, setMapData] = useState<MapData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)

  // Layer state
  const [layers, setLayers] = useState<MapLayerInfo[]>([])
  const [activeLayerId, setActiveLayerId] = useState("overworld")

  // World structure editor
  const [editorOpen, setEditorOpen] = useState(false)
  const [reloadTrigger, setReloadTrigger] = useState(0)
  // Edit mode: when ON, locations are draggable; when OFF (default), drag = pan map
  const [editMode, setEditMode] = useState(false)
  // Keyboard shortcut E to toggle edit mode
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "e" && !e.ctrlKey && !e.metaKey && !e.altKey
          && !(e.target instanceof HTMLInputElement)
          && !(e.target instanceof HTMLTextAreaElement)
          && !(e.target instanceof HTMLSelectElement)) {
        setEditMode(prev => !prev)
      }
    }
    window.addEventListener("keydown", handler)
    return () => window.removeEventListener("keydown", handler)
  }, [])

  // Legend state
  const [legendOpen, setLegendOpen] = useState(false)

  // Conflict markers toggle (off by default)
  const [showConflicts, setShowConflicts] = useState(false)

  // Mention count filter
  const [minMentions, setMinMentions] = useState(1)
  const [maxMentionCount, setMaxMentionCount] = useState(1)
  const [debouncedMinMentions, setDebouncedMinMentions] = useState(1)

  // Tier collapse/expand
  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(new Set())

  // Right panel tab
  const [rightTab, setRightTab] = useState<"geography" | "trajectory">("geography")

  // Focus location — synced with cross-module store (Map ↔ Timeline linking)
  const storeFocusLoc = useVisualizationFocusStore((s) => s.focusLocation)
  const storeFocusSource = useVisualizationFocusStore((s) => s.source)
  const setStoreFocusLoc = useVisualizationFocusStore((s) => s.setFocusLocation)
  const [focusLocation, setFocusLocationLocal] = useState<string | null>(null)

  // When timeline sends a focus location, apply it locally.
  // Must also depend on mapData — flyTo needs layout data to find coordinates.
  useEffect(() => {
    if (storeFocusLoc && storeFocusSource === "timeline" && mapData) {
      // Delay to ensure NovelMap SVG init + zoom setup is complete
      const timer = setTimeout(() => setFocusLocationLocal(storeFocusLoc), 500)
      return () => clearTimeout(timer)
    }
  }, [storeFocusLoc, storeFocusSource, mapData])

  // Wrapper: update both local and store
  const setFocusLocation = useCallback((name: string | null) => {
    setFocusLocationLocal(name)
    setStoreFocusLoc(name, "map")
  }, [setStoreFocusLoc])

  // Editing location (drag-to-reposition on GeoMap)
  const [editingLocation, setEditingLocation] = useState<string | null>(null)

  // Rebuild hierarchy
  const [rebuilding, setRebuilding] = useState(false)
  const [rebuildProgress, setRebuildProgress] = useState("")
  const [rebuildLogs, setRebuildLogs] = useState<string[]>([])
  const rebuildLogsEndRef = useRef<HTMLDivElement>(null)
  // Auto-scroll rebuild logs
  useEffect(() => {
    rebuildLogsEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [rebuildLogs])
  const [rebuildResult, setRebuildResult] = useState<HierarchyRebuildResult | null>(null)
  const [selectedChanges, setSelectedChanges] = useState<Set<number>>(new Set())
  const [applying, setApplying] = useState(false)

  // Export state
  const [exporting, setExporting] = useState(false)
  const [exportProgress, setExportProgress] = useState("")

  // Loading stage animation
  const [loadingStage, setLoadingStage] = useState("加载地图数据...")
  const loadingTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const loadingStartRef = useRef<number>(0)

  // Trajectory state
  const [selectedPerson, setSelectedPerson] = useState<string | null>(null)
  const [playing, setPlaying] = useState(false)
  const [playIndex, setPlayIndex] = useState(0)
  const [playSpeed, setPlaySpeed] = useState(800) // ms per step: 1200=slow, 800=normal, 400=fast
  const playTimer = useRef<ReturnType<typeof setInterval> | null>(null)
  const mapHandle = useRef<NovelMapHandle>(null)

  // Active layer type for background color
  const activeLayerType = useMemo(() => {
    const layer = layers.find((l) => l.layer_id === activeLayerId)
    return layer?.layer_type ?? "overworld"
  }, [layers, activeLayerId])

  useEffect(() => { recordTabVisit("map") }, [])

  // Load data
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    trackEvent("view_map")

    const layerParam =
      activeLayerId !== "overworld" ? activeLayerId : undefined
    fetchMapData(novelId, chapterStart, chapterEnd, layerParam)
      .then((data) => {
        if (cancelled) return
        if (data.analyzed_range && data.analyzed_range[0] > 0) {
          setAnalyzedRange(data.analyzed_range[0], data.analyzed_range[1])
        }
        if (data.world_structure?.layers) {
          setLayers(data.world_structure.layers)
        }
        setMapData(data)
        // Apply mention filter defaults — scope to current layer
        const layoutNames = new Set((data.layout ?? []).map((li: { name: string }) => li.name))
        const layerLocs = layoutNames.size > 0
          ? (data.locations ?? []).filter((l: { name: string }) => layoutNames.has(l.name))
          : data.locations ?? []
        const layerCount = layerLocs.length
        const suggested = layerCount > 300 ? 3 : layerCount > 150 ? 2 : 1
        const maxMC = Math.max(1, ...layerLocs.map((l: { mention_count: number }) => l.mention_count))
        setMinMentions(suggested)
        setDebouncedMinMentions(suggested)
        setMaxMentionCount(maxMC)
      })
      .catch(() => {
        if (!cancelled) setError("地图加载失败，请重试")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [novelId, chapterStart, chapterEnd, activeLayerId, setAnalyzedRange, reloadTrigger])

  // Loading stage text animation (time-driven)
  useEffect(() => {
    if (loading) {
      loadingStartRef.current = Date.now()
      setLoadingStage("加载地图数据...")
      loadingTimerRef.current = setInterval(() => {
        const elapsed = Date.now() - loadingStartRef.current
        if (elapsed < 1500) setLoadingStage("加载地图数据...")
        else if (elapsed < 3000) setLoadingStage("聚合地点与轨迹...")
        else if (elapsed < 6000) setLoadingStage("计算地理坐标...")
        else if (elapsed < 10000) setLoadingStage("求解空间布局...")
        else setLoadingStage("优化布局中，请稍候...")
      }, 500)
    } else {
      if (loadingTimerRef.current) {
        clearInterval(loadingTimerRef.current)
        loadingTimerRef.current = null
      }
    }
    return () => {
      if (loadingTimerRef.current) {
        clearInterval(loadingTimerRef.current)
      }
    }
  }, [loading])

  // Debounce mention filter (150ms)
  useEffect(() => {
    const t = setTimeout(() => setDebouncedMinMentions(minMentions), 150)
    return () => clearTimeout(t)
  }, [minMentions])

  const locations = mapData?.locations ?? []
  const trajectories = mapData?.trajectories ?? {}
  const layout = mapData?.layout ?? []
  const layoutMode = mapData?.layout_mode ?? "hierarchy"
  const terrainUrl = mapData?.terrain_url ?? null
  const regionBoundaries = mapData?.region_boundaries
  const portals = mapData?.portals

  // ── Collapsed tiers ────────────────────────────────────
  const COLLAPSED_TIERS = new Set(["site", "building"])

  // Scope locations to current layer (layout contains only current layer's positions)
  const layerLocationNames = useMemo(
    () => new Set(layout.map((l) => l.name)),
    [layout],
  )
  const layerLocations = useMemo(
    () => (layout.length > 0 ? locations.filter((l) => layerLocationNames.has(l.name)) : locations),
    [locations, layout, layerLocationNames],
  )

  // ── Combined filtering: mention count → tier collapse ──
  const { filteredLocations, collapsedChildCount } = useMemo(() => {
    // Step 1: mention count filter (scoped to current layer)
    const afterMention = debouncedMinMentions <= 1
      ? layerLocations
      : layerLocations.filter((l) => l.mention_count >= debouncedMinMentions)

    // Step 2: tier collapse — hide site/building unless parent is expanded
    // Skip tier collapse for small layers (non-overworld) where it's too aggressive
    const skipCollapse = afterMention.length <= 100
    const result: typeof locations = []
    const childCount = new Map<string, number>()

    for (const loc of afterMention) {
      const tier = loc.tier ?? "city"
      // v0.68: Never collapse high-frequency locations (core landmarks)
      const isCoreLandmark = loc.mention_count >= 8
      if (!skipCollapse && !isCoreLandmark && COLLAPSED_TIERS.has(tier) && loc.parent && !expandedNodes.has(loc.parent)) {
        // Collapsed — count it under its parent
        childCount.set(loc.parent, (childCount.get(loc.parent) ?? 0) + 1)
      } else {
        result.push(loc)
      }
    }
    return { filteredLocations: result, collapsedChildCount: childCount }
  }, [layerLocations, debouncedMinMentions, expandedNodes])

  const filteredLayout = useMemo(() => {
    const nameSet = new Set(filteredLocations.map((l) => l.name))
    return layout.filter((item) => item.is_portal || nameSet.has(item.name))
  }, [layout, filteredLocations])

  // ── Visible locations (fog of war: active) ────────────────
  const visibleLocationNames = useMemo(() => {
    const set = new Set<string>()
    for (const loc of filteredLocations) {
      set.add(loc.name)
    }
    return set
  }, [filteredLocations])

  // ── Revealed locations (fog of war: previously seen) ──────
  const revealedLocationNames = useMemo(() => {
    const names = mapData?.revealed_location_names
    if (!names || names.length === 0) return undefined
    return new Set(names)
  }, [mapData?.revealed_location_names])

  // ── Conflict count for toggle badge ──
  const conflictCount = useMemo(() => {
    const cs = mapData?.location_conflicts
    if (!cs?.length) return 0
    return new Set(cs.map((c) => c.entity)).size
  }, [mapData?.location_conflicts])

  // ── Icons used in current data (for legend) ──
  const usedIcons = useMemo(() => {
    const icons = new Set<string>()
    for (const loc of locations) {
      icons.add(loc.icon ?? "generic")
    }
    return icons
  }, [locations])

  // ── Person list sorted by trajectory length ──
  const personList = useMemo(
    () =>
      Object.keys(trajectories).sort(
        (a, b) => (trajectories[b]?.length ?? 0) - (trajectories[a]?.length ?? 0),
      ),
    [trajectories],
  )

  const selectedTrajectory = useMemo(
    () => (selectedPerson ? trajectories[selectedPerson] ?? [] : []),
    [selectedPerson, trajectories],
  )

  // Visible trajectory points (for animation)
  const visibleTrajectory = useMemo(() => {
    if (!playing && playIndex === 0) return selectedTrajectory
    return selectedTrajectory.slice(0, playIndex + 1)
  }, [selectedTrajectory, playing, playIndex])

  // Current location during playback
  const currentLocation = useMemo(() => {
    if (visibleTrajectory.length === 0) return null
    return visibleTrajectory[visibleTrajectory.length - 1].location
  }, [visibleTrajectory])

  // Stay durations
  const stayDurations = useMemo(() => {
    const durations = new Map<string, number>()
    for (const traj of selectedTrajectory) {
      durations.set(traj.location, (durations.get(traj.location) ?? 0) + 1)
    }
    return durations
  }, [selectedTrajectory])

  const hasTrajectory = selectedTrajectory.length > 0

  // ── Layer tab handler ──
  const handleLayerChange = useCallback(
    (layerId: string) => {
      setActiveLayerId(layerId)
      setSelectedPerson(null)
    },
    [],
  )

  // ── Portal click → switch layer tab ──
  const handlePortalClick = useCallback(
    (targetLayerId: string) => {
      setActiveLayerId(targetLayerId)
      setSelectedPerson(null)
    },
    [],
  )

  // ── Tier collapse/expand handlers ──
  const handleToggleExpand = useCallback((parentName: string) => {
    setExpandedNodes((prev) => {
      const next = new Set(prev)
      if (next.has(parentName)) next.delete(parentName)
      else next.add(parentName)
      return next
    })
  }, [])

  const handleExpandAll = useCallback(() => {
    const parents = new Set<string>()
    for (const loc of locations) {
      if (loc.parent) parents.add(loc.parent)
    }
    setExpandedNodes(parents)
  }, [locations])

  const handleCollapseAll = useCallback(() => {
    setExpandedNodes(new Set())
  }, [])

  // ── Export handler ──
  const handleExport = useCallback(async () => {
    const svgEl = mapHandle.current?.getSvgElement()
    if (!svgEl || exporting) return

    setExporting(true)
    setExportProgress("准备中...")

    try {
      await exportMapToPng(svgEl, {
        onProgress: setExportProgress,
        onSuccess: () => {
          setExporting(false)
          setExportProgress("")
          setToast("地图已导出")
          setTimeout(() => setToast(null), 3000)
        },
        onError: () => {
          setExporting(false)
          setExportProgress("")
          setToast("导出失败")
          setTimeout(() => setToast(null), 4000)
        },
      })
    } catch {
      setExporting(false)
      setExportProgress("")
      setToast("导出失败")
      setTimeout(() => setToast(null), 4000)
    }
  }, [exporting])

  // ── Animation controls ──
  const startPlay = useCallback(() => {
    if (selectedTrajectory.length === 0) return
    setPlayIndex(0)
    setPlaying(true)
  }, [selectedTrajectory])

  const stopPlay = useCallback(() => {
    setPlaying(false)
    if (playTimer.current) {
      clearInterval(playTimer.current)
      playTimer.current = null
    }
  }, [])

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

  useEffect(() => {
    stopPlay()
    setPlayIndex(0)
  }, [selectedPerson, stopPlay])

  // ── Handlers ──
  const handleLocationClick = useCallback(
    (name: string) => {
      openEntityCard(name, "location")
    },
    [openEntityCard],
  )

  // Navigate map to a location (fly to + highlight, no entity card)
  const handleGeoLocationClick = useCallback(
    (name: string) => {
      setFocusLocation(focusLocation === name ? null : name)
    },
    [focusLocation, setFocusLocation],
  )

  // Enter edit mode for a location (crosshair + drag)
  const handleEditLocation = useCallback((name: string) => {
    setEditingLocation(name)
    setFocusLocation(null)
  }, [])

  // Handle drag end: save new lat/lng and exit edit mode
  const handleEditDragEnd = useCallback(
    (name: string, lat: number, lng: number) => {
      if (!novelId) return
      saveGeoLocationOverride(novelId, name, lat, lng).then(() => {
        setToast(`「${name}」位置已更新`)
        setTimeout(() => setToast(null), 3000)
        // Update local geo_coords immediately for visual feedback
        setMapData((prev) => {
          if (!prev?.geo_coords) return prev
          return {
            ...prev,
            geo_coords: { ...prev.geo_coords, [name]: { lat, lng } },
          }
        })
      })
      setEditingLocation(null)
    },
    [novelId],
  )

  const handleEditCancel = useCallback(() => {
    setEditingLocation(null)
  }, [])

  const handleDragEnd = useCallback(
    (name: string, x: number, y: number) => {
      if (!novelId) return
      saveLocationOverride(novelId, name, x, y).then(() => {
        setToast("位置已保存，下次刷新地图将以此为锚定")
        setTimeout(() => setToast(null), 3000)
      })
    },
    [novelId],
  )

  return (
    <VisualizationLayout>
      <div className="flex h-full flex-col">
        <div className="flex shrink-0 items-end justify-between gap-3 border-b border-stone-100 px-5 py-3.5">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">可视化 · 空间</div>
            <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">地点地图</h1>
          </div>
          <span className="max-w-sm truncate text-[11px] text-stone-500">
            {locations.length > 0 ? `${filteredLocations.length} / ${locations.length} 个地点` : "地点层级与人物行动路径"}
          </span>
        </div>
        {/* Layer tabs */}
        <MapLayerTabs
          layers={layers}
          activeLayerId={activeLayerId}
          onLayerChange={handleLayerChange}
        />

        <div className="flex flex-1 min-h-0">
        {/* Main: D3+SVG map */}
        <div className="relative flex-1">
          {loading && (
            <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--c-surface)]/60">
              <div className="flex flex-col items-center gap-2">
                <Loader2 className="size-5 animate-spin text-stone-400" />
                <p className="text-stone-500 text-sm">{loadingStage}</p>
              </div>
            </div>
          )}

          {error ? (
            <div className="absolute inset-0 flex items-center justify-center">
              <p className="text-xs text-red-500">{error}</p>
            </div>
          ) : !loading && locations.length === 0 ? (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
                <MapIcon size={22} strokeWidth={1.5} className="text-stone-300" />
              </div>
              <p className="text-xs text-stone-500">完成章节分析后，地点会在这里生成地图</p>
            </div>
          ) : null}

          {/* Hierarchy mode hint */}
          {!loading && layoutMode === "hierarchy" && locations.length > 0 && (
            <div className="absolute top-3 left-1/2 -translate-x-1/2 z-10 rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-xs text-amber-700 shadow-sm">
              空间约束不足，使用层级布局
            </div>
          )}

          {/* Bottom-left control stack */}
          <div className="absolute bottom-3 left-3 z-10 flex flex-col gap-1.5">
            {/* Quality metrics panel (constraint mode only, after data loaded) */}
            {mapData && layoutMode !== "geographic" && (
              <MapQualityPanel qualityMetrics={mapData.quality_metrics} />
            )}

            {/* Mention count filter slider */}
            {maxMentionCount > 1 && (
              <div className="rounded-xl border border-stone-200 bg-[var(--c-surface)]/95 px-2.5 py-2 w-44">
                <div className="flex items-center justify-between mb-1">
                  <label className="text-stone-500 text-[11px]">
                    最少提及: {minMentions}
                  </label>
                  <span className="text-[10px] text-stone-400">
                    {filteredLocations.length} / {layerLocations.length}
                  </span>
                </div>
                <input
                  type="range"
                  min={1}
                  max={Math.min(maxMentionCount, 30)}
                  value={minMentions}
                  onChange={(e) => setMinMentions(Number(e.target.value))}
                  className="w-full h-1 accent-emerald-500"
                />
              </div>
            )}

            {/* Expand / Collapse all */}
            {collapsedChildCount.size > 0 && (
              <div className="flex gap-1">
                <button
                  onClick={expandedNodes.size > 0 ? handleCollapseAll : handleExpandAll}
                  className="rounded-xl border border-stone-200 bg-[var(--c-surface)]/95 px-2.5 py-1.5 text-[11px] text-stone-500 hover:text-stone-800 transition-colors"
                >
                  {expandedNodes.size > 0 ? "全部折叠" : "全部展开"}
                </button>
              </div>
            )}

            {/* Conflict markers toggle */}
            {conflictCount > 0 && layoutMode !== "geographic" && (
              <button
                onClick={() => setShowConflicts((v) => !v)}
                className={cn(
                  "flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-[11px] transition-colors",
                  showConflicts
                    ? "border-red-300 bg-red-50 text-red-700 dark:border-red-800 dark:bg-red-950 dark:text-red-400"
                    : "border-stone-200 bg-[var(--c-surface)]/95 text-stone-500 hover:text-stone-800",
                )}
              >
                <span className={cn(
                  "inline-block size-2 rounded-full",
                  showConflicts ? "bg-red-500" : "bg-muted-foreground/40",
                )} />
                冲突 {conflictCount}
              </button>
            )}

            {/* WebGL 渲染器切换 — 隐藏直到副本切换锁死问题修复 */}

            {/* Export map button (NovelMap only) */}
            {layoutMode !== "geographic" && (
              <button
                onClick={handleExport}
                disabled={exporting}
                className={cn(
                  "flex items-center gap-1.5 rounded-xl border border-stone-200 bg-[var(--c-surface)]/95 px-2.5 py-1.5 text-[11px] transition-colors text-stone-500 hover:text-stone-800",
                  exporting && "opacity-60 cursor-not-allowed",
                )}
              >
                {exporting ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Download className="h-3 w-3" />
                )}
                {exporting ? exportProgress || "导出中..." : "导出全图"}
              </button>
            )}

            {/* Legend (hide in geographic mode — icons are fantasy-specific) */}
            {layoutMode !== "geographic" && (
              <MapLegend
                open={legendOpen}
                usedIcons={usedIcons}
                onToggle={() => setLegendOpen((v) => !v)}
              />
            )}
          </div>

          {/* Toast (non-rebuild) */}
          {toast && !rebuilding && (
            <div className="absolute top-3 right-3 z-20 rounded-xl border border-stone-200 bg-[var(--c-surface)] px-3 py-2 text-xs shadow-md">
              {toast}
            </div>
          )}

          {/* Rebuild progress dialog (centered, detailed) */}
          <RebuildProgressDialog
            rebuilding={rebuilding}
            progress={rebuildProgress}
            logs={rebuildLogs}
            logsEndRef={rebuildLogsEndRef}
          />

          {/* Current trajectory info bar */}
          {hasTrajectory && currentLocation && (
            <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-10 rounded-full border border-stone-200 bg-[var(--c-surface)]/95 px-4 py-1.5 shadow-md flex items-center gap-2">
              <span className="text-xs">
                {selectedPerson}: {currentLocation}
                {playing && visibleTrajectory.length > 0 && (
                  <span className="text-stone-400 ml-1">
                    (Ch.{visibleTrajectory[visibleTrajectory.length - 1].chapter})
                  </span>
                )}
              </span>
            </div>
          )}

          {!loading && locations.length > 0 && (
            layoutMode === "geographic" && mapData?.geo_coords && activeLayerId === "overworld" ? (
              <GeoMap
                locations={filteredLocations}
                geoCoords={mapData.geo_coords}
                trajectoryPoints={visibleTrajectory}
                currentLocation={currentLocation}
                focusLocation={focusLocation}
                editingLocation={editingLocation}
                onLocationClick={handleLocationClick}
                onEditLocation={handleEditLocation}
                onEditDragEnd={handleEditDragEnd}
                onEditCancel={handleEditCancel}
              />
            ) : (
              <NovelMap
                ref={mapHandle}
                decor={mapDecor(mapData)}
                locations={filteredLocations}
                layout={filteredLayout}
                allLocations={locations}
                allLayout={layout}
                layoutMode={layoutMode}
                layerType={activeLayerType}
                terrainUrl={terrainUrl}
                rivers={mapData?.rivers}
                roads={mapData?.roads}
                landmasses={mapData?.landmasses}
                shelves={mapData?.shelves}
                visibleLocationNames={visibleLocationNames}
                revealedLocationNames={revealedLocationNames}
                regionBoundaries={regionBoundaries}
                portals={portals}
                trajectoryPoints={visibleTrajectory}
                allTrajectoryPoints={selectedTrajectory}
                currentLocation={currentLocation}
                stayDurations={stayDurations}
                playing={playing}
                playIndex={playIndex}
                canvasSize={mapData?.canvas_size}
                spatialScale={mapData?.spatial_scale}
                focusLocation={focusLocation}
                locationConflicts={showConflicts ? mapData?.location_conflicts : undefined}
                collapsedChildCount={collapsedChildCount}
                spaceTheme={mapData?.space_theme}
                editMode={editMode}
                onLocationClick={handleLocationClick}
                onLocationDragEnd={handleDragEnd}
                onPortalClick={handlePortalClick}
                onToggleExpand={handleToggleExpand}
              />
            )
          )}

        </div>

        {/* Right panel */}
        <div className="w-80 flex-shrink-0 border-l flex flex-col">
          {/* Header: tabs + action buttons */}
          <div className="p-2 border-b space-y-1.5">
            {/* Row 1: Tab buttons */}
            <div className="flex gap-1">
              <Button
                variant={rightTab === "geography" ? "default" : "outline"}
                size="xs"
                onClick={() => setRightTab("geography")}
              >
                地理上下文
              </Button>
              <Button
                variant={rightTab === "trajectory" ? "default" : "outline"}
                size="xs"
                onClick={() => setRightTab("trajectory")}
              >
                人物轨迹
              </Button>
            </div>
            {/* Row 2: Action buttons */}
            <div className="flex gap-1">
              <Button
                variant="outline"
                size="xs"
                disabled={rebuilding}
                onClick={async () => {
                  if (!novelId || rebuilding) return
                  setRebuilding(true)
                  setRebuildLogs([])
                  const addLog = (msg: string) => {
                    setRebuildProgress(msg)
                    setRebuildLogs(prev => [...prev, `${new Date().toLocaleTimeString()} ${msg}`])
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
                    setReloadTrigger(t => t + 1)
                    addLog("[完成] 智能重绘")
                    setTimeout(() => { setRebuilding(false); setRebuildProgress("") }, 2000)
                  } catch (e) {
                    addLog(`[失败] ${errorMessage(e, "未知错误")}`)
                    setTimeout(() => { setRebuilding(false); setRebuildProgress("") }, 4000)
                  }
                }}
              >
                <RefreshCw className={cn("h-3 w-3 mr-1", rebuilding && "animate-spin")} />
                {rebuilding ? "重绘中..." : "智能重绘"}
              </Button>
              <Button
                variant={editMode ? "default" : "outline"}
                size="xs"
                onClick={() => setEditMode(prev => !prev)}
                className={editMode ? "bg-orange-600 hover:bg-orange-700 text-white" : ""}
                title="切换编辑模式 (E)"
              >
                {editMode ? <Pencil className="mr-1 h-3 w-3" /> : <Lock className="mr-1 h-3 w-3" />}
                {editMode ? "编辑中" : "查看"}
              </Button>
              <Button
                variant="outline"
                size="xs"
                onClick={() => setEditorOpen(true)}
              >
                编辑世界
              </Button>
            </div>
          </div>

          {/* Content area */}
          <div className="flex-1 overflow-auto">
            {rightTab === "geography" ? (
              <GeographyPanel
                context={mapData?.geography_context ?? []}
                onLocationClick={handleGeoLocationClick}
              />
            ) : (
              <TrajectoryPanel
                personList={personList}
                selectedPerson={selectedPerson}
                trajectories={trajectories}
                selectedTrajectory={selectedTrajectory}
                playing={playing}
                playIndex={playIndex}
                playSpeed={playSpeed}
                stayDurations={stayDurations}
                onSelectPerson={(person) => setSelectedPerson(person)}
                onPlay={startPlay}
                onStop={stopPlay}
                onSpeedChange={setPlaySpeed}
                onSeek={(index) => setPlayIndex(index)}
                onLocationClick={(location) => {
                  handleGeoLocationClick(location)
                  openEntityCard(location, "location")
                }}
              />
            )}
          </div>
        </div>

        {novelId && <EntityCardDrawer novelId={novelId} />}
        {novelId && (
          <WorldStructureEditor
            novelId={novelId}
            open={editorOpen}
            onClose={() => setEditorOpen(false)}
            onStructureChanged={() => setReloadTrigger((n) => n + 1)}
          />
        )}

        {/* Hierarchy changes preview Dialog */}
        <HierarchyChangesDialog
          result={rebuildResult}
          selectedChanges={selectedChanges}
          applying={applying}
          onSelectAll={() => {
            if (!rebuildResult) return
            setSelectedChanges(new Set(rebuildResult.changes.map((_, i) => i)))
          }}
          onSelectNone={() => setSelectedChanges(new Set())}
          onToggleChange={(idx) => {
            setSelectedChanges((prev) => {
              const next = new Set(prev)
              if (next.has(idx)) next.delete(idx)
              else next.add(idx)
              return next
            })
          }}
          onClose={() => setRebuildResult(null)}
          onApply={() => {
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
                setReloadTrigger((n) => n + 1)
              })
              .catch(() => {
                setToast("应用变更失败")
                setTimeout(() => setToast(null), 4000)
              })
              .finally(() => setApplying(false))
          }}
        />
        </div>
      </div>
    </VisualizationLayout>
  )
}
