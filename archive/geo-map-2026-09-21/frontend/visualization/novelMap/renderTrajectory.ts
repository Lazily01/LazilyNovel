/**
 * 轨迹渲染：渐进轨迹线 + 章节点/途经点 + 播放脉冲标记，
 * 播放自动平移（近边缘时把当前点移到视口中心），以及全景缩略圆点。
 * 无 React 依赖；组件负责 svg 就绪判断。
 */
import * as d3Selection from "d3-selection"
import * as d3Shape from "d3-shape"
import * as d3Zoom from "d3-zoom"
import type { MapLayoutItem, MapLocation, TrajectoryPoint } from "@/api/types"
import type { Point } from "@/lib/edgeDistortion"
import { TIER_DOT_RADIUS } from "./tiers"
import { locationColor } from "./style"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

interface TrajectoryCtx {
  darkBg: boolean
  layoutMap: Map<string, MapLayoutItem>
  allTrajectoryPoints?: TrajectoryPoint[]
  trajectoryPoints?: TrajectoryPoint[]
  stayDurations?: Map<string, number>
  isPlaying?: boolean
  currentPlayIndex?: number
}

/** 轨迹：全量虚线背景 + 可见实线前景 + 节点/标签 + 播放脉冲。 */
export function renderTrajectory(svg: SvgSel, ctx: TrajectoryCtx): void {
  const trajG = svg.select("#trajectory")
  trajG.selectAll("*").remove()

  const { darkBg, layoutMap, stayDurations, isPlaying, currentPlayIndex } = ctx
  // Use full trajectory for background, visible slice for foreground
  const allPts = ctx.allTrajectoryPoints ?? ctx.trajectoryPoints
  if (!allPts || allPts.length === 0) return

  // Resolve all trajectory point coordinates
  const allCoords: Point[] = []
  const allChapters: number[] = []
  for (const pt of allPts) {
    const item = layoutMap.get(pt.location)
    if (item) {
      allCoords.push([item.x, item.y])
      allChapters.push(pt.chapter)
    }
  }

  // Resolve visible trajectory point coordinates
  const visPts = ctx.trajectoryPoints ?? []
  const visCoords: Point[] = []
  for (const pt of visPts) {
    const item = layoutMap.get(pt.location)
    if (item) visCoords.push([item.x, item.y])
  }

  if (allCoords.length < 2) return

  const lineGen = d3Shape
    .line<Point>()
    .x((d) => d[0])
    .y((d) => d[1])
    .curve(d3Shape.curveCardinal.tension(0.5))

  // Background path: full trajectory, dashed, low opacity
  trajG
    .append("path")
    .attr("class", "traj-bg")
    .attr("d", lineGen(allCoords)!)
    .attr("fill", "none")
    .attr("stroke", "#f59e0b")
    .attr("stroke-width", 3)
    .attr("stroke-opacity", 0.2)
    .attr("stroke-dasharray", "8,6")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")

  // Foreground path: visible trajectory, solid, high opacity
  if (visCoords.length >= 2) {
    trajG
      .append("path")
      .attr("class", "traj-fg")
      .attr("d", lineGen(visCoords)!)
      .attr("fill", "none")
      .attr("stroke", "#f59e0b")
      .attr("stroke-width", 3)
      .attr("stroke-opacity", 0.85)
      .attr("stroke-linecap", "round")
      .attr("stroke-linejoin", "round")
  }

  // Draw waypoint circles + chapter labels
  // Track which locations have been labeled to avoid duplicate labels at same location
  const labeledLocs = new Set<string>()
  for (let i = 0; i < allCoords.length; i++) {
    const coord = allCoords[i]
    const pt = allPts[i]
    const isVisible = i < visPts.length
    const isCurrent = isPlaying && i === (currentPlayIndex ?? 0)
    const isWaypoint = !!(pt as TrajectoryPoint & { waypoint?: boolean }).waypoint
    const stay = stayDurations?.get(pt.location) ?? 0
    const baseR = isWaypoint ? 3 : Math.min(4 + stay * 1.5, 12)

    if (isWaypoint) {
      // Waypoint: small diamond (rotated square) to distinguish from chapter stops
      const s = baseR * 1.4
      trajG
        .append("rect")
        .attr("class", "traj-dot")
        .attr("x", coord[0] - s)
        .attr("y", coord[1] - s)
        .attr("width", s * 2)
        .attr("height", s * 2)
        .attr("data-base-r", baseR)
        .attr("transform", `rotate(45 ${coord[0]} ${coord[1]})`)
        .attr("fill", isVisible ? "#fb923c" : "#fdba74")
        .attr("fill-opacity", isVisible ? 0.8 : 0.2)
        .attr("stroke", isVisible ? "#fff" : "#fdba74")
        .attr("stroke-width", 1)
        .attr("stroke-opacity", isVisible ? 0.8 : 0.2)
        .append("title")
        .text(`${pt.location}（途经）`)
    } else {
      // Regular chapter stop: circle
      trajG
        .append("circle")
        .attr("class", "traj-dot")
        .attr("cx", coord[0])
        .attr("cy", coord[1])
        .attr("r", baseR)
        .attr("data-base-r", baseR)
        .attr("fill", isVisible ? "#d97706" : "#f59e0b")
        .attr("fill-opacity", isVisible ? 1 : 0.25)
        .attr("stroke", isVisible ? "#fff" : "#f59e0b")
        .attr("stroke-width", 1.5)
        .attr("stroke-opacity", isVisible ? 1 : 0.3)
        .append("title")
        .text(stay > 1 ? `${pt.location} — 停留 ${stay} 章` : pt.location)
    }

    // AnalysisChapter label (only first occurrence at each location)
    if (!labeledLocs.has(pt.location)) {
      labeledLocs.add(pt.location)
      trajG
        .append("text")
        .attr("class", "traj-label")
        .attr("x", coord[0])
        .attr("y", coord[1] - baseR - 3)
        .attr("text-anchor", "middle")
        .attr("font-size", 9)
        .attr("fill", darkBg ? "#fbbf24" : "#92400e")
        .attr("fill-opacity", isVisible ? 0.7 : 0.2)
        .style("pointer-events", "none")
        .text(`Ch.${allChapters[i]}`)
    }

    // Pulse marker at current playback position
    if (isCurrent) {
      // Inner glow circle
      trajG
        .append("circle")
        .attr("class", "traj-pulse-inner")
        .attr("cx", coord[0])
        .attr("cy", coord[1])
        .attr("r", 6)
        .attr("data-base-r", 6)
        .attr("fill", "#f59e0b")
        .attr("stroke", "#fff")
        .attr("stroke-width", 2)

      // Outer pulsing ring
      const pulseOuter = trajG
        .append("circle")
        .attr("class", "traj-pulse-outer")
        .attr("cx", coord[0])
        .attr("cy", coord[1])
        .attr("r", 14)
        .attr("data-base-r", 14)
        .attr("fill", "none")
        .attr("stroke", "#f59e0b")
        .attr("stroke-width", 2)

      // SVG animate for radius pulse
      pulseOuter
        .append("animate")
        .attr("attributeName", "r")
        .attr("values", "10;18;10")
        .attr("dur", "1.5s")
        .attr("repeatCount", "indefinite")

      // SVG animate for opacity pulse
      pulseOuter
        .append("animate")
        .attr("attributeName", "opacity")
        .attr("values", "0.6;0.1;0.6")
        .attr("dur", "1.5s")
        .attr("repeatCount", "indefinite")
    }
  }
}

export interface PlaybackRefs {
  zoomRef: { current: d3Zoom.ZoomBehavior<SVGSVGElement, unknown> | null }
  transformRef: { current: d3Zoom.ZoomTransform }
}

/** 播放自动平移：当前点进入视口 20% 边缘带时，平滑移到视口中心。 */
export function autoPanToPlayback(
  svgNode: SVGSVGElement,
  refs: PlaybackRefs,
  ctx: Pick<TrajectoryCtx, "trajectoryPoints" | "currentPlayIndex" | "layoutMap">,
): void {
  const { trajectoryPoints, currentPlayIndex, layoutMap } = ctx
  if (!refs.zoomRef.current) return
  if (!trajectoryPoints || trajectoryPoints.length === 0) return
  const idx = currentPlayIndex ?? 0
  if (idx >= trajectoryPoints.length) return

  const pt = trajectoryPoints[idx]
  const item = layoutMap.get(pt.location)
  if (!item) return

  const svgW = svgNode.clientWidth || 800
  const svgH = svgNode.clientHeight || 600
  const t = refs.transformRef.current

  // Current screen position of the trajectory point
  const screenX = item.x * t.k + t.x
  const screenY = item.y * t.k + t.y

  // If the point is within 20% of viewport edge, pan to center it
  const marginX = svgW * 0.2
  const marginY = svgH * 0.2
  if (
    screenX < marginX || screenX > svgW - marginX ||
    screenY < marginY || screenY > svgH - marginY
  ) {
    const svg = d3Selection.select(svgNode)
    svg
      .transition()
      .duration(300)
      .call(
        refs.zoomRef.current.transform,
        d3Zoom.zoomIdentity
          .translate(svgW / 2 - item.x * t.k, svgH / 2 - item.y * t.k)
          .scale(t.k),
      )
  }
}

interface OverviewCtx {
  layout: MapLayoutItem[]
  locMap: Map<string, MapLocation>
  visibleLocationNames: Set<string>
  revealedLocationNames?: Set<string>
  currentLocation?: string | null
}

/** 全景缩略圆点：按 可见/已揭示/当前 三态着色。 */
export function renderOverviewDots(svg: SvgSel, ctx: OverviewCtx): void {
  const dotsG = svg.select("#overview-dots")
  dotsG.selectAll("*").remove()

  const revealed = ctx.revealedLocationNames ?? new Set<string>()
  const locationItems = ctx.layout.filter((item) => !item.is_portal)

  for (const item of locationItems) {
    const loc = ctx.locMap.get(item.name)
    const isActive = ctx.visibleLocationNames.has(item.name)
    const isRevealed = !isActive && revealed.has(item.name)
    const isCurrent = ctx.currentLocation === item.name
    const locRole = loc?.role

    const typeColor = locationColor(loc?.type ?? "", item.name)
    let color: string
    let opacity: number

    if (isCurrent) {
      color = "#f59e0b"
      opacity = 1
    } else if (isActive) {
      color = typeColor
      opacity = 0.8
    } else if (isRevealed) {
      color = "#9ca3af"
      opacity = 0.3
    } else {
      color = typeColor
      opacity = 0.2
    }

    // Role-based adjustments for active locations
    const tier = loc?.tier ?? "city"
    let dotRadius = TIER_DOT_RADIUS[tier] ?? 3
    if (isActive && locRole === "referenced") {
      opacity *= 0.5
      dotRadius *= 0.7
    } else if (isActive && locRole === "boundary") {
      opacity *= 0.6
      dotRadius *= 0.7
    }

    const dot = dotsG
      .append("circle")
      .attr("cx", item.x)
      .attr("cy", item.y)
      .attr("r", dotRadius)
      .attr("fill", color)
      .attr("opacity", opacity)

    if (isCurrent) {
      dot
        .attr("stroke", "#92400e")
        .attr("stroke-width", 1.5)
    }
  }
}
