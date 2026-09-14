import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react"
import * as d3Selection from "d3-selection"
import * as d3Zoom from "d3-zoom"
import "d3-transition"
import type {
  Landmass,
  LocationConflict,
  MapLayoutItem,
  MapLocation,
  PortalInfo,
  RegionBoundary,
  TrajectoryPoint,
} from "@/api/types"
import type { RoughSVG } from "roughjs/bin/svg"
import { generateHullTerritories } from "@/lib/hullTerritoryGenerator"
import { SPACE_THEME } from "@/lib/mapRenderer/spaceTheme"
import { generateTerrainHints } from "@/lib/terrainHints"
import {
  DEFAULT_CANVAS,
  getMapBgColor,
  isDarkBackground,
  ICON_NAMES,
} from "./novelMap/style"
import {
  TIER_MIN_SCALE,
  TIER_WEIGHT,
  TIER_TEXT_SIZE,
  TIER_ICON_SIZE,
  TIERS,
  getVisibleTiers,
} from "./novelMap/tiers"
import {
  type LabelRect,
  computeLabelLayout,
} from "./novelMap/labelLayout"
import { initMapSvg } from "./novelMap/svgSetup"
import {
  renderTerrainImage,
  renderTerrainHints,
  renderRivers,
  renderRoads,
} from "./novelMap/renderLayers"
import { renderCoastline } from "./novelMap/renderCoastline"
import { renderRegions, renderTerritories } from "./novelMap/renderRegionLabels"
import { renderTrajectory, autoPanToPlayback, renderOverviewDots } from "./novelMap/renderTrajectory"
import { renderLocations } from "./novelMap/renderLocations"
import { setupLocationDrag } from "./novelMap/locationDrag"
import { renderPortals, buildConflictIndex, renderConflictMarkers } from "./novelMap/renderMarkers"


// ── Props ───────────────────────────────────────────
export interface NovelMapProps {
  locations: MapLocation[]
  layout: MapLayoutItem[]
  allLocations?: MapLocation[]   // unfiltered, for stable coastline/territories
  allLayout?: MapLayoutItem[]    // unfiltered, for stable coastline/territories
  layoutMode: "constraint" | "hierarchy" | "layered" | "geographic"
  layerType?: string
  terrainUrl: string | null
  visibleLocationNames: Set<string>
  revealedLocationNames?: Set<string>
  regionBoundaries?: RegionBoundary[]
  portals?: PortalInfo[]
  rivers?: { points: number[][]; width: number }[]
  roads?: { from: string; to: string; points: number[][] }[]
  landmasses?: Landmass[]
  shelves?: [number, number][][]
  trajectoryPoints?: TrajectoryPoint[]
  allTrajectoryPoints?: TrajectoryPoint[]  // full trajectory (for background dashed path)
  currentLocation?: string | null
  stayDurations?: Map<string, number>
  playing?: boolean
  playIndex?: number
  canvasSize?: { width: number; height: number }
  spatialScale?: string
  focusLocation?: string | null
  locationConflicts?: LocationConflict[]
  collapsedChildCount?: Map<string, number>
  spaceTheme?: boolean
  /** 装饰风格：terrain = 噪声地形+手绘海岸线（玄幻默认）；paper = 干净纸面（写实书） */
  decor?: "terrain" | "paper"
  editMode?: boolean
  onLocationClick?: (name: string) => void
  onLocationDragEnd?: (name: string, x: number, y: number) => void
  onPortalClick?: (targetLayerId: string) => void
  onToggleExpand?: (parentName: string) => void
}

export interface NovelMapHandle {
  fitToLocations: () => void
  getSvgElement: () => SVGSVGElement | null
}

// ── Popup state ─────────────────────────────────────
interface PopupState {
  x: number
  y: number
  content: "location" | "portal"
  name: string
  locType?: string
  parent?: string
  mentionCount?: number
  targetLayer?: string
  targetLayerName?: string
}

// ── Component ───────────────────────────────────────
export const NovelMap = forwardRef<NovelMapHandle, NovelMapProps>(
  function NovelMap(
    {
      locations,
      layout,
      allLocations,
      allLayout,
      layoutMode,
      layerType,
      visibleLocationNames,
      revealedLocationNames,
      regionBoundaries,
      portals,
      rivers,
      roads,
      landmasses,
      shelves,
      terrainUrl,
      trajectoryPoints,
      allTrajectoryPoints,
      currentLocation,
      stayDurations,
      playing: isPlaying,
      playIndex: currentPlayIndex,
      canvasSize: canvasSizeProp,
      focusLocation,
      locationConflicts,
      collapsedChildCount,
      spaceTheme: spaceThemeProp,
      decor = "terrain",
      editMode,
      onLocationClick,
      onLocationDragEnd,
      onPortalClick,
      onToggleExpand,
    },
    ref,
  ) {
    const containerRef = useRef<HTMLDivElement>(null)
    const svgRef = useRef<SVGSVGElement | null>(null)
    const roughCanvasRef = useRef<RoughSVG | null>(null)
    const zoomRef = useRef<d3Zoom.ZoomBehavior<SVGSVGElement, unknown> | null>(null)
    const transformRef = useRef<d3Zoom.ZoomTransform>(d3Zoom.zoomIdentity)
    const [currentScale, setCurrentScale] = useState(1)
    const [mapReady, setMapReady] = useState(false)
    // fit-to-view 时的实际缩放倍数：地点分布越散，fit 缩放越小，
    // 层级显示阈值需要随之降低，否则建筑级在默认视图全是小点
    const [fitScale, setFitScale] = useState(0)
    const [popup, setPopup] = useState<PopupState | null>(null)
    const [iconDefs, setIconDefs] = useState<Map<string, string>>(new Map())

    // Stable refs for callbacks
    const onClickRef = useRef(onLocationClick)
    onClickRef.current = onLocationClick
    const onDragEndRef = useRef(onLocationDragEnd)
    onDragEndRef.current = onLocationDragEnd
    const onPortalClickRef = useRef(onPortalClick)
    onPortalClickRef.current = onPortalClick
    const onToggleExpandRef = useRef(onToggleExpand)
    onToggleExpandRef.current = onToggleExpand

    const canvasW = canvasSizeProp?.width ?? DEFAULT_CANVAS.width
    const canvasH = canvasSizeProp?.height ?? DEFAULT_CANVAS.height
    const darkBg = spaceThemeProp || isDarkBackground(layoutMode, layerType)
    // paper 模式：固定暖纸底，替代按层取的冷灰底（写实/小尺度书）
    const bgColor = decor === "paper"
      ? "#f5f0e3"
      : spaceThemeProp ? SPACE_THEME.bg : getMapBgColor(layoutMode, layerType)

    // Scale factor for tier visibility thresholds on large canvases.
    // Default canvas is 1600px; cosmic scale is 8000px. At fit-to-view,
    // the zoom level is proportionally lower, so we divide thresholds by
    // the canvas-to-default ratio to keep labels visible.
    // 同时按内容自适应：地点散得越开（fit 缩放越小），阈值降得越多
    // ——建筑阈值取「2 倍 fit 缩放」，城市级在 fit 下即可见。
    const tierScaleDivisor = Math.max(
      1,
      canvasW / DEFAULT_CANVAS.width,
      fitScale > 0 ? 1.5 / Math.max(fitScale, 0.05) : 0,
    )

    // Build layout lookup
    const layoutMap = useMemo(() => {
      const m = new Map<string, MapLayoutItem>()
      for (const item of layout) m.set(item.name, item)
      return m
    }, [layout])

    // Build location lookup
    const locMap = useMemo(() => {
      const m = new Map<string, MapLocation>()
      for (const loc of locations) m.set(loc.name, loc)
      return m
    }, [locations])

    // Territory generation (uses filtered data — territories represent visible groupings)
    const territories = useMemo(
      () => generateHullTerritories(locations, layout, { width: canvasW, height: canvasH }, landmasses),
      [locations, layout, canvasW, canvasH, landmasses],
    )

    // Terrain texture hints (use full data for stable decorations)
    const terrainHints = useMemo(
      () => generateTerrainHints(allLocations ?? locations, allLayout ?? layout, { width: canvasW, height: canvasH }, darkBg),
      [allLocations, locations, allLayout, layout, canvasW, canvasH, darkBg],
    )

    // ── Load SVG icons ──────────────────────────────
    useEffect(() => {
      let cancelled = false
      const defs = new Map<string, string>()

      Promise.all(
        ICON_NAMES.map(async (name) => {
          try {
            // map-icons 由主应用 Vite public 静态服务托管
            const resp = await fetch(`/map-icons/${name}.svg`)
            const text = await resp.text()
            // Extract inner SVG content
            const match = text.match(/<svg[^>]*>([\s\S]*)<\/svg>/i)
            if (match) {
              defs.set(name, match[1])
            }
          } catch {
            // graceful fallback
          }
        }),
      ).then(() => {
        if (!cancelled) setIconDefs(defs)
      })

      return () => { cancelled = true }
    }, [])

    // ── Initialize SVG + d3-zoom ────────────────────
    useEffect(() => {
      if (!containerRef.current) return
      return initMapSvg(
        containerRef.current,
        { svgRef, roughCanvasRef, zoomRef, transformRef },
        {
          canvasW,
          canvasH,
          bgColor,
          darkBg,
          spaceThemeProp: spaceThemeProp ?? false,
          layoutMode,
          layerType,
          decor,
          setCurrentScale,
          setMapReady,
          clearPopup: () => setPopup(null),
        },
      )
    }, [canvasW, canvasH, layoutMode, layerType, bgColor, darkBg, spaceThemeProp, decor])

    // ── Terrain image (Whittaker biome bottom layer) ──────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady || !terrainUrl || spaceThemeProp || decor === "paper") return
      renderTerrainImage(
        d3Selection.select(svgRef.current),
        { canvasW, canvasH, darkBg, spaceTheme: spaceThemeProp ?? false, rough: roughCanvasRef.current },
        terrainUrl,
      )
    }, [mapReady, terrainUrl, canvasW, canvasH, darkBg])

    // ── Render terrain texture hints ─────────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady || spaceThemeProp || decor === "paper") return
      renderTerrainHints(d3Selection.select(svgRef.current), terrainHints)
    }, [mapReady, terrainHints])

    // ── Render rivers (rough.js hand-drawn) ──────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady || spaceThemeProp) return
      renderRivers(
        d3Selection.select(svgRef.current),
        { canvasW, canvasH, darkBg, spaceTheme: spaceThemeProp ?? false, rough: roughCanvasRef.current },
        rivers ?? [],
      )
    }, [mapReady, rivers, darkBg])

    // ── Render road network (rough.js dashed lines) ──────────
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderRoads(
        d3Selection.select(svgRef.current),
        { canvasW, canvasH, darkBg, spaceTheme: spaceThemeProp ?? false, rough: roughCanvasRef.current },
        roads ?? [],
      )
    }, [mapReady, roads, darkBg, spaceThemeProp])

    // ── Render coastline + ocean fill (rough.js) ──────────
    useEffect(() => {
      if (!svgRef.current || !mapReady || !roughCanvasRef.current || spaceThemeProp) return
      renderCoastline(d3Selection.select(svgRef.current), {
        canvasW,
        canvasH,
        darkBg,
        rough: roughCanvasRef.current,
        landmasses,
        shelves,
        layout,
        allLayout,
        decor,
      })
    }, [mapReady, landmasses, shelves, allLayout, layout, canvasW, canvasH, darkBg])

    // ── Render regions (text-only labels, no polygon boundaries) ───
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderRegions(
        d3Selection.select(svgRef.current),
        { canvasW, canvasH, darkBg, rough: roughCanvasRef.current },
        regionBoundaries ?? [],
      )
    }, [mapReady, regionBoundaries, canvasW, canvasH, darkBg])

    // ── Render territories (rough.js hand-drawn hulls) ──────
    useEffect(() => {
      if (!svgRef.current || !mapReady || spaceThemeProp) return
      renderTerritories(
        d3Selection.select(svgRef.current),
        { canvasW, canvasH, darkBg, rough: roughCanvasRef.current, decor },
        territories,
      )
    }, [mapReady, territories, canvasW, canvasH, darkBg])

    // ── Render trajectory (progressive drawing + pulse marker) ──
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderTrajectory(d3Selection.select(svgRef.current), {
        darkBg,
        layoutMap,
        allTrajectoryPoints,
        trajectoryPoints,
        stayDurations,
        isPlaying,
        currentPlayIndex,
      })
    }, [mapReady, trajectoryPoints, allTrajectoryPoints, layoutMap, darkBg, stayDurations, isPlaying, currentPlayIndex])

    // ── Auto-pan to follow playback ────────────────────
    useEffect(() => {
      if (!isPlaying || !svgRef.current || !zoomRef.current) return
      autoPanToPlayback(
        svgRef.current,
        { zoomRef, transformRef },
        { trajectoryPoints, currentPlayIndex, layoutMap },
      )
    }, [isPlaying, currentPlayIndex, trajectoryPoints, layoutMap])

    // ── Render overview dots ─────────────────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderOverviewDots(d3Selection.select(svgRef.current), {
        layout,
        locMap,
        visibleLocationNames,
        revealedLocationNames,
        currentLocation,
      })
    }, [mapReady, layout, locMap, visibleLocationNames, revealedLocationNames, currentLocation])

    // ── Render location icons + labels (counter-scaled) ──
    useEffect(() => {
      if (!svgRef.current || !mapReady || iconDefs.size === 0) return
      const svg = d3Selection.select(svgRef.current)
      renderLocations(svg, {
        darkBg,
        spaceThemeProp: spaceThemeProp ?? false,
        layoutMode,
        iconDefs,
        locMap,
        layout,
        visibleLocationNames,
        revealedLocationNames,
        currentLocation,
        collapsedChildCount,
        onClick: onClickRef.current,
        onToggleExpand: onToggleExpandRef.current,
      })
      // Setup drag on location groups
      setupDrag(svg)
    }, [
      mapReady, layout, locMap, locations, iconDefs,
      visibleLocationNames, revealedLocationNames, currentLocation, darkBg,
      collapsedChildCount, spaceThemeProp,
    ])

    // ── Setup drag behavior (only in edit mode) ──────
    const setupDrag = useCallback(
      (svg: d3Selection.Selection<SVGSVGElement, unknown, null, undefined>) => {
        setupLocationDrag(svg, {
          editMode: editMode ?? false,
          locMap,
          iconDefs,
          transformRef,
          onDragEnd: (...args) => onDragEndRef.current?.(...args),
        })
      },
      [locMap, iconDefs, editMode],
    )

    // ── Render portals ───────────────────────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderPortals(d3Selection.select(svgRef.current), {
        darkBg,
        layout,
        layoutMap,
        locMap,
        portals,
        onPortalClick: (p) =>
          setPopup({
            x: p.x,
            y: p.y,
            content: "portal",
            name: p.name,
            targetLayer: p.targetLayer,
            targetLayerName: p.targetLayerName,
          }),
      })
    }, [mapReady, layout, portals, layoutMap, darkBg])

    // ── Render conflict markers ─────────────────────────
    // Build conflict index: location name -> conflict descriptions
    const conflictIndex = useMemo(() => buildConflictIndex(locationConflicts), [locationConflicts])

    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      renderConflictMarkers(d3Selection.select(svgRef.current), {
        darkBg,
        layout,
        layoutMap,
        locMap,
        portals,
        onConflictClick: (p) =>
          setPopup({
            x: p.x,
            y: p.y,
            content: "location",
            name: p.name,
            locType: p.locType,
            parent: p.parent,
            mentionCount: p.mentionCount,
          }),
      }, conflictIndex)
    }, [mapReady, layout, conflictIndex, locMap])

    // ── Zoom-based visibility + counter-scale + collision detection ──
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      const svg = d3Selection.select(svgRef.current)
      const k = currentScale

      // Tier visibility — fade in over 30% of threshold range instead of hard cut
      for (const tier of TIERS) {
        const minScale = (TIER_MIN_SCALE[tier] ?? 1.2) / tierScaleDivisor
        const fadeRange = minScale * 0.3
        const tierOpacity = Math.min(1, Math.max(0, (k - minScale + fadeRange) / fadeRange))
        svg
          .select(`#locations-${tier}`)
          .style("display", tierOpacity > 0 ? "" : "none")
          .style("opacity", tierOpacity)
      }

      // Counter-scale: keep icons + labels at constant screen size
      svg.selectAll<SVGGElement, unknown>(".location-item").each(function () {
        const g = d3Selection.select(this)
        const x = parseFloat(g.attr("data-x"))
        const y = parseFloat(g.attr("data-y"))
        if (isNaN(x) || isNaN(y)) return
        // Translate to position, scale by 1/k, translate back
        g.attr("transform", `translate(${x},${y}) scale(${1 / k}) translate(${-x},${-y})`)
      })

      // Trajectory counter-scale: keep stroke-width, circle radius, and labels constant
      svg.selectAll<SVGPathElement, unknown>(".traj-bg, .traj-fg")
        .attr("stroke-width", 3 / k)
      svg.selectAll<SVGCircleElement, unknown>(".traj-dot, .traj-pulse-inner, .traj-pulse-outer")
        .each(function () {
          const el = d3Selection.select(this)
          const baseR = parseFloat(el.attr("data-base-r") ?? "5")
          el.attr("r", baseR / k)
            .attr("stroke-width", (el.classed("traj-pulse-inner") ? 2 : 1.5) / k)
        })
      svg.selectAll<SVGTextElement, unknown>(".traj-label")
        .attr("font-size", 9 / k)

      // Collision detection — build screen-space label rects
      const labelRects: LabelRect[] = []
      svg.selectAll<SVGGElement, unknown>(".location-item").each(function () {
        const g = d3Selection.select(this)
        // Check if this tier is visible (include fading-in tiers)
        const tier = g.attr("data-tier") ?? "city"
        const minScale = (TIER_MIN_SCALE[tier] ?? 1.2) / tierScaleDivisor
        const fadeRange = minScale * 0.3
        if (k < minScale - fadeRange) return

        const name = g.attr("data-name") ?? ""
        const x = parseFloat(g.attr("data-x"))
        const y = parseFloat(g.attr("data-y"))
        if (isNaN(x) || isNaN(y)) return

        const loc = locMap.get(name)
        const mention = loc?.mention_count ?? 0
        const tierW = TIER_WEIGHT[tier] ?? 1
        const fontSize = TIER_TEXT_SIZE[tier] ?? 12
        const iconSize = TIER_ICON_SIZE[tier] ?? 20

        // Estimate label dimensions in screen pixels
        const labelW = name.length * fontSize + 4
        const labelH = fontSize + 4
        const iconScreenX = x * k
        const iconScreenY = y * k

        // Default position (bottom) for the initial rect — computeLabelLayout will try all anchors
        const defaultDy = iconSize / 2 + fontSize * 0.9
        labelRects.push({
          x: iconScreenX - labelW / 2,
          y: iconScreenY + defaultDy - labelH / 2,
          w: labelW,
          h: labelH,
          name,
          priority: tierW * 1000 + mention,
          iconScreenX,
          iconScreenY,
          labelW,
          labelH,
          iconSize,
          fontSize,
        })
      })

      const labelLayout = computeLabelLayout(labelRects)

      // Apply label placement (position + text-anchor + visibility)
      svg.selectAll<SVGGElement, unknown>(".location-item").each(function () {
        const g = d3Selection.select(this)
        const name = g.attr("data-name") ?? ""
        const label = g.select(".loc-label")
        const placement = labelLayout.get(name)
        if (placement) {
          const x = parseFloat(g.attr("data-x"))
          const y = parseFloat(g.attr("data-y"))
          // offsetX/Y are screen-space constants; counter-scale at (x,y) maps
          // label offset (labelX - x) → (labelX - x)/k in canvas, then zoom
          // restores it to (labelX - x) in screen-space — constant regardless of k.
          label
            .attr("x", x + placement.offsetX)
            .attr("y", y + placement.offsetY)
            .attr("text-anchor", placement.textAnchor)
            .style("display", "")
        } else {
          label.style("display", "none")
        }
      })

      // Territory labels fade at high zoom
      svg
        .select("#territory-labels")
        .style("opacity", k < 2 ? 1 : 0.3)
      svg
        .select("#region-labels")
        .style("opacity", k < 1.5 ? 1 : 0.3)

      // Overview dots fade at high zoom
      svg
        .select("#overview-dots")
        .style("opacity", k > 1.5 ? 0.3 : 1)
    }, [mapReady, currentScale, locMap, tierScaleDivisor])

    // ── Fit to locations ─────────────────────────────
    const fitToLocations = useCallback(() => {
      if (!svgRef.current || !zoomRef.current || layout.length === 0) return

      const svg = d3Selection.select(svgRef.current)
      const svgNode = svgRef.current
      const svgWidth = svgNode.clientWidth || svgNode.getBoundingClientRect().width
      const svgHeight = svgNode.clientHeight || svgNode.getBoundingClientRect().height

      if (svgWidth === 0 || svgHeight === 0) return

      // Compute bounding box of all layout items
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
      for (const item of layout) {
        if (item.x < minX) minX = item.x
        if (item.y < minY) minY = item.y
        if (item.x > maxX) maxX = item.x
        if (item.y > maxY) maxY = item.y
      }

      const padding = 60
      const bboxW = maxX - minX || 100
      const bboxH = maxY - minY || 100
      const scale = Math.min(
        (svgWidth - padding * 2) / bboxW,
        (svgHeight - padding * 2) / bboxH,
        5, // max zoom
      )
      setFitScale(scale)
      const cx = (minX + maxX) / 2
      const cy = (minY + maxY) / 2

      const transform = d3Zoom.zoomIdentity
        .translate(svgWidth / 2, svgHeight / 2)
        .scale(scale)
        .translate(-cx, -cy)

      svg
        .transition()
        .duration(500)
        .call(zoomRef.current.transform, transform)
    }, [layout])

    useImperativeHandle(ref, () => ({
      fitToLocations,
      getSvgElement: () => svgRef.current,
    }), [fitToLocations])

    // Auto-fit when layout changes
    useEffect(() => {
      if (mapReady && layout.length > 0 && !focusLocation) {
        const t = setTimeout(fitToLocations, 200)
        return () => clearTimeout(t)
      }
    }, [mapReady, layout, fitToLocations, focusLocation])

    // ── Focus location: pan + zoom + persistent highlight ──
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      const svg = d3Selection.select(svgRef.current)
      const focusG = svg.select<SVGGElement>("#focus-overlay")
      focusG.selectAll("*").remove()

      if (!focusLocation || !zoomRef.current) return
      // Use allLayout (unfiltered) for flyTo lookup — filtered layout may not contain the target
      const flyLayout = allLayout && allLayout.length > 0 ? allLayout : layout
      const flyLocs = allLocations && allLocations.length > 0 ? allLocations : locations
      // Try exact match first, then fallback to parent location
      let item = flyLayout.find((l) => l.name === focusLocation)
      if (!item) {
        const loc = flyLocs.find((l) => l.name === focusLocation)
        if (loc?.parent) {
          item = flyLayout.find((l) => l.name === loc.parent)
        }
      }
      if (!item) return

      const svgEl = svgRef.current
      const svgWidth = svgEl.clientWidth || 800
      const svgHeight = svgEl.clientHeight || 600

      // Compute scale from full layout extent (not filtered subset)
      const xs = flyLayout.map((l) => l.x)
      const ys = flyLayout.map((l) => l.y)
      const dataW = Math.max(1, Math.max(...xs) - Math.min(...xs))
      const dataH = Math.max(1, Math.max(...ys) - Math.min(...ys))
      const targetViewW = dataW * 0.3
      const targetViewH = dataH * 0.3
      const scaleForView = Math.min(svgWidth / targetViewW, svgHeight / targetViewH)
      const focusScale = Math.min(Math.max(scaleForView, 0.3), 4.0)
      const transform = d3Zoom.zoomIdentity
        .translate(svgWidth / 2, svgHeight / 2)
        .scale(focusScale)
        .translate(-item.x, -item.y)

      svg
        .transition()
        .duration(600)
        .call(zoomRef.current.transform as unknown as (sel: unknown, t: unknown) => void, transform)

      // Counter-scaled focus group: constant screen size regardless of zoom
      const k = transformRef.current.k || focusScale
      const focusItem = focusG
        .append("g")
        .attr("transform", `translate(${item.x},${item.y}) scale(${1 / k}) translate(${-item.x},${-item.y})`)

      // Persistent highlight ring (stays until focus clears)
      const ringR = 22
      focusItem
        .append("circle")
        .attr("cx", item.x)
        .attr("cy", item.y)
        .attr("r", ringR)
        .attr("fill", "rgba(245, 158, 11, 0.12)")
        .attr("stroke", "#f59e0b")
        .attr("stroke-width", 2.5)
        .attr("stroke-dasharray", "6,3")

      // Persistent label above the location
      focusItem
        .append("text")
        .attr("x", item.x)
        .attr("y", item.y - ringR - 6)
        .attr("text-anchor", "middle")
        .attr("font-size", 14)
        .attr("font-weight", "bold")
        .attr("fill", "#f59e0b")
        .attr("stroke", darkBg ? "rgba(0,0,0,0.7)" : "#ffffff")
        .attr("stroke-width", 3)
        .attr("paint-order", "stroke")
        .text(focusLocation)
    }, [focusLocation, locations, allLocations, layout, allLayout, mapReady, darkBg])

    // Update focus overlay counter-scale when zoom changes
    useEffect(() => {
      if (!svgRef.current || !mapReady || !focusLocation) return
      const svg = d3Selection.select(svgRef.current)
      const focusG = svg.select<SVGGElement>("#focus-overlay")
      const item = layout.find((l) => l.name === focusLocation)
      if (!item) return
      const k = currentScale
      focusG.select("g")
        .attr("transform", `translate(${item.x},${item.y}) scale(${1 / k}) translate(${-item.x},${-item.y})`)
    }, [currentScale, focusLocation, layout, mapReady])

    // ── Keyboard shortcuts ───────────────────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady) return

      function handleKeyDown(e: KeyboardEvent) {
        const tag = (e.target as HTMLElement)?.tagName
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return

        if (e.key === "Home") {
          e.preventDefault()
          fitToLocations()
        } else if ((e.key === "=" || e.key === "+") && svgRef.current && zoomRef.current) {
          e.preventDefault()
          d3Selection
            .select(svgRef.current)
            .transition()
            .duration(200)
            .call(zoomRef.current.scaleBy, 1.3)
        } else if (e.key === "-" && svgRef.current && zoomRef.current) {
          e.preventDefault()
          d3Selection
            .select(svgRef.current)
            .transition()
            .duration(200)
            .call(zoomRef.current.scaleBy, 0.77)
        }
      }

      window.addEventListener("keydown", handleKeyDown)
      return () => window.removeEventListener("keydown", handleKeyDown)
    }, [mapReady, fitToLocations])

    // ── Close popup on SVG click ─────────────────────
    useEffect(() => {
      if (!svgRef.current || !mapReady) return
      const svg = d3Selection.select(svgRef.current)
      svg.on("click.popup", () => setPopup(null))
      return () => { svg.on("click.popup", null) }
    }, [mapReady])

    // ── Popup screen position ────────────────────────
    const popupScreenPos = useMemo(() => {
      if (!popup) return null
      const t = transformRef.current
      return {
        x: popup.x * t.k + t.x,
        y: popup.y * t.k + t.y,
      }

    }, [popup, currentScale])

    return (
      <div className="relative h-full w-full">
        <div ref={containerRef} className="h-full w-full" />

        {/* Vignette is now rendered as SVG overlay (#vignette-overlay) for both light and dark modes */}

        {/* Zoom indicator (bottom-left) — paper 模式下隐藏：
            这些层级名词会被误读成地名（「大洲/国/区域」），纸面图靠图例与树表达层级 */}
        {decor !== "paper" && (
          <div
            className="pointer-events-none absolute bottom-2 left-2 text-[11px] px-2 py-1"
            style={{ color: "rgba(120,120,120,0.8)" }}
          >
            {getVisibleTiers(currentScale, tierScaleDivisor)}
          </div>
        )}

        {/* Toolbar (top-right) */}
        <div className="absolute top-3 right-3 flex flex-col gap-1 z-10">
          <button
            type="button"
            title="查看全貌"
            className="rounded border bg-background/90 px-2 py-1 text-sm shadow hover:bg-background"
            onClick={fitToLocations}
          >
            ⌂
          </button>
          <button
            type="button"
            title="放大"
            className="rounded border bg-background/90 px-2 py-1 text-sm shadow hover:bg-background"
            onClick={() => {
              if (svgRef.current && zoomRef.current) {
                d3Selection
                  .select(svgRef.current)
                  .transition()
                  .duration(200)
                  .call(zoomRef.current.scaleBy, 1.5)
              }
            }}
          >
            +
          </button>
          <button
            type="button"
            title="缩小"
            className="rounded border bg-background/90 px-2 py-1 text-sm shadow hover:bg-background"
            onClick={() => {
              if (svgRef.current && zoomRef.current) {
                d3Selection
                  .select(svgRef.current)
                  .transition()
                  .duration(200)
                  .call(zoomRef.current.scaleBy, 0.67)
              }
            }}
          >
            −
          </button>
        </div>

        {/* Popup overlay */}
        {popup && popupScreenPos && (
          <div
            className="absolute z-20 rounded-lg border bg-background shadow-lg p-3"
            style={{
              left: popupScreenPos.x + 12,
              top: popupScreenPos.y - 10,
              maxWidth: 220,
              fontSize: 13,
            }}
            onClick={(e) => e.stopPropagation()}
          >
            {popup.content === "location" ? (
              <>
                <div className="font-semibold mb-1">{popup.name}</div>
                <div className="text-muted-foreground text-[11px] mb-1">
                  {popup.locType}
                  {popup.parent ? ` · ${popup.parent}` : ""}
                </div>
                <div className="text-muted-foreground text-[11px] mb-1.5">
                  出现 {popup.mentionCount} 章
                </div>
                {conflictIndex.has(popup.name) && (
                  <div className="text-[11px] text-red-500 mb-1.5 border-t border-red-200 pt-1">
                    {conflictIndex.get(popup.name)!.map((desc, i) => (
                      <div key={i} className="mb-0.5">{desc}</div>
                    ))}
                  </div>
                )}
                <button
                  className="text-[11px] text-blue-500 underline"
                  onClick={() => {
                    onClickRef.current?.(popup.name)
                    setPopup(null)
                  }}
                >
                  查看卡片
                </button>
                <button
                  className="text-[11px] text-muted-foreground ml-3"
                  onClick={() => setPopup(null)}
                >
                  关闭
                </button>
              </>
            ) : (
              <>
                <div className="font-semibold mb-1">{popup.name}</div>
                <div className="text-muted-foreground text-[11px] mb-1.5">
                  通往: {popup.targetLayerName}
                </div>
                <button
                  className="text-[11px] text-blue-500 underline"
                  onClick={() => {
                    onPortalClickRef.current?.(popup.targetLayer!)
                    setPopup(null)
                  }}
                >
                  进入地图
                </button>
                <button
                  className="text-[11px] text-muted-foreground ml-3"
                  onClick={() => setPopup(null)}
                >
                  关闭
                </button>
              </>
            )}
          </div>
        )}
      </div>
    )
  },
)
