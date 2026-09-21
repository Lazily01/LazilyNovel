/**
 * 传送门与冲突标记渲染。无 React 依赖；
 * 点击通过 onPortalClick / onConflictClick 回调上报（组件负责 setPopup）。
 */
import * as d3Selection from "d3-selection"
import type { LocationConflict, MapLayoutItem, MapLocation, PortalInfo } from "@/api/types"
import { PORTAL_COLORS } from "./style"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface PortalClickPayload {
  x: number
  y: number
  name: string
  targetLayer: string
  targetLayerName: string
}

export interface ConflictClickPayload {
  x: number
  y: number
  name: string
  locType: string
  parent: string
  mentionCount: number
}

interface MarkersCtx {
  darkBg: boolean
  layout: MapLayoutItem[]
  layoutMap: Map<string, MapLayoutItem>
  locMap: Map<string, MapLocation>
  portals?: PortalInfo[]
  onPortalClick?: (p: PortalClickPayload) => void
  onConflictClick?: (p: ConflictClickPayload) => void
}

export function renderPortals(svg: SvgSel, ctx: MarkersCtx): void {
  const portalsG = svg.select("#portals")
  portalsG.selectAll("*").remove()

  // Portal items from layout
  const portalItems = ctx.layout.filter((item) => item.is_portal)
  const portalInfoMap = new Map<string, PortalInfo>()
  if (ctx.portals) {
    for (const p of ctx.portals) portalInfoMap.set(p.name, p)
  }

  const allPortals: {
    name: string
    x: number
    y: number
    targetLayer: string
    targetLayerName: string
    color: string
  }[] = []

  for (const item of portalItems) {
    const info = portalInfoMap.get(item.name)
    const targetLayer = info?.target_layer ?? item.target_layer ?? ""
    const color = PORTAL_COLORS[targetLayer] ?? PORTAL_COLORS.overworld
    allPortals.push({
      name: item.name,
      x: item.x,
      y: item.y,
      targetLayer,
      targetLayerName: info?.target_layer_name ?? targetLayer,
      color,
    })
  }

  // Also add portals from props not in layout
  if (ctx.portals) {
    const layoutNames = new Set(portalItems.map((p) => p.name))
    for (const p of ctx.portals) {
      if (layoutNames.has(p.name)) continue
      const srcItem = ctx.layoutMap.get(p.source_location)
      if (!srcItem) continue
      const color = PORTAL_COLORS[p.target_layer] ?? PORTAL_COLORS.overworld
      allPortals.push({
        name: p.name,
        x: srcItem.x,
        y: srcItem.y,
        targetLayer: p.target_layer,
        targetLayerName: p.target_layer_name,
        color,
      })
    }
  }

  for (const portal of allPortals) {
    const portalG = portalsG
      .append("g")
      .style("cursor", "pointer")

    portalG
      .append("text")
      .attr("x", portal.x)
      .attr("y", portal.y)
      .attr("text-anchor", "middle")
      .attr("dominant-baseline", "central")
      .attr("font-size", "20px")
      .attr("fill", portal.color)
      .attr("stroke", ctx.darkBg ? "rgba(0,0,0,0.6)" : "rgba(255,255,255,0.8)")
      .attr("stroke-width", 2)
      .attr("paint-order", "stroke")
      .text("⊙")

    portalG.on("click", (event: MouseEvent) => {
      event.stopPropagation()
      ctx.onPortalClick?.({
        x: portal.x,
        y: portal.y,
        name: portal.name,
        targetLayer: portal.targetLayer,
        targetLayerName: portal.targetLayerName,
      })
    })
  }
}

/** location name → 冲突描述列表 索引（含 direction/distance 双向配对）。 */
export function buildConflictIndex(
  locationConflicts?: LocationConflict[],
): Map<string, string[]> {
  const idx = new Map<string, string[]>()
  if (!locationConflicts?.length) return idx
  for (const c of locationConflicts) {
    if (!c.entity) continue
    const existing = idx.get(c.entity) ?? []
    existing.push(c.description)
    idx.set(c.entity, existing)
    // Direction/distance conflicts involve a pair — mark the other location too
    const other = c.details?.other as string | undefined
    if (other && (c.type === "direction" || c.type === "distance")) {
      const otherList = idx.get(other) ?? []
      otherList.push(c.description)
      idx.set(other, otherList)
    }
  }
  return idx
}

export function renderConflictMarkers(
  svg: SvgSel,
  ctx: MarkersCtx,
  conflictIndex: Map<string, string[]>,
): void {
  const conflictG = svg.select("#conflict-markers")
  conflictG.selectAll("*").remove()

  if (conflictIndex.size === 0) return

  for (const item of ctx.layout) {
    if (item.is_portal) continue
    const descriptions = conflictIndex.get(item.name)
    if (!descriptions) continue

    // Red dashed pulse ring
    const ring = conflictG
      .append("circle")
      .attr("cx", item.x)
      .attr("cy", item.y)
      .attr("r", 18)
      .attr("fill", "none")
      .attr("stroke", "#ef4444")
      .attr("stroke-width", 1.5)
      .attr("stroke-dasharray", "4 3")
      .attr("opacity", 0.8)

    // Pulse animation: scale the ring
    const animateScale = () => {
      ring
        .attr("r", 18)
        .attr("opacity", 0.8)
        .transition()
        .duration(1200)
        .attr("r", 26)
        .attr("opacity", 0.2)
        .on("end", animateScale)
    }
    animateScale()

    // Click handler: show conflict details in popup
    conflictG
      .append("circle")
      .attr("cx", item.x)
      .attr("cy", item.y)
      .attr("r", 20)
      .attr("fill", "transparent")
      .style("cursor", "pointer")
      .on("click", (event: MouseEvent) => {
        event.stopPropagation()
        const loc = ctx.locMap.get(item.name)
        ctx.onConflictClick?.({
          x: item.x,
          y: item.y,
          name: item.name,
          locType: loc?.type ?? "",
          parent: loc?.parent ?? "",
          mentionCount: loc?.mention_count ?? 0,
        })
      })
  }
}
