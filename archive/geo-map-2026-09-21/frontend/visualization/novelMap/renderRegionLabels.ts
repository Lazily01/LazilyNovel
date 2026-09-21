/**
 * 区域标签渲染：regions 弧形文字标签 + territories 手绘凸包（rough.js）。
 * 无 React 依赖；调用前由组件确认 svg 已就绪。
 */
import * as d3Selection from "d3-selection"
import type { RoughSVG } from "roughjs/bin/svg"
import type { RegionBoundary } from "@/api/types"
import type { Territory } from "@/lib/hullTerritoryGenerator"
import { hashString, polygonCentroid, polygonToPath } from "./atmosphere"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface RegionLabelsCtx {
  canvasW: number
  canvasH: number
  darkBg: boolean
  rough: RoughSVG | null
  /** paper 模式（写实书）：领土只描边不填充，避免排线喧宾夺主 */
  decor?: "terrain" | "paper"
}

/** regions：沿二次贝塞尔弧排布的文字标签（无多边形边界）。 */
export function renderRegions(
  svg: SvgSel,
  ctx: RegionLabelsCtx,
  regionBoundaries: RegionBoundary[],
): void {
  const { canvasH, darkBg } = ctx
  const regionsG = svg.select("#regions")
  const labelsG = svg.select("#region-labels")
  regionsG.selectAll("*").remove()
  labelsG.selectAll("*").remove()

  // Access <defs> for arc path definitions; clean up old arcs
  const defs = svg.select("defs")
  defs.selectAll("path[id^='region-arc-']").remove()

  if (!regionBoundaries || regionBoundaries.length === 0) return

  for (const rb of regionBoundaries) {
    const [cx, cy] = rb.center

    // 1. Compute horizontal span from polygon
    let minX = Infinity, maxX = -Infinity
    for (const [px] of rb.polygon) {
      if (px < minX) minX = px
      if (px > maxX) maxX = px
    }
    const span = maxX - minX

    // 2. Arc sizing — wide enough for text with generous spacing
    const fontSize = 26
    const letterSpacing = 14 // wider spacing for map feel
    const nameLen = rb.region_name.length
    const charWidth = fontSize + letterSpacing
    const textWidth = nameLen * charWidth
    const arcWidth = Math.max(textWidth * 1.5, Math.min(span * 0.75, 500))
    const halfArc = arcWidth / 2

    // 3. Bend direction: top half bends down, bottom half bends up
    //    15% sagitta for clearly visible curvature
    const bendDown = cy < canvasH / 2
    const sagitta = arcWidth * 0.15 * (bendDown ? 1 : -1)

    // 4. Quadratic Bezier arc path
    const pathId = `region-arc-${hashString(rb.region_name)}`
    const startX = cx - halfArc
    const endX = cx + halfArc
    const controlY = cy + sagitta

    defs.append("path")
      .attr("id", pathId)
      .attr("d", `M${startX},${cy} Q${cx},${controlY} ${endX},${cy}`)

    // 5. Text along arc
    const text = labelsG
      .append("text")
      .attr("fill", darkBg ? "#ffffff" : "#8b7355")
      .attr("opacity", darkBg ? 0.55 : 0.45)
      .attr("font-size", `${fontSize}px`)
      .attr("font-weight", "300")
      .attr("letter-spacing", `${letterSpacing}px`)
      .attr("filter", "url(#hand-drawn)")
      .style("pointer-events", "none")

    text
      .append("textPath")
      .attr("startOffset", "50%")
      .attr("text-anchor", "middle")
      .text(rb.region_name)
      .each(function () {
        this.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", `#${pathId}`)
        this.setAttribute("href", `#${pathId}`)
      })
  }
}

/** territories：rough.js 手绘凸包 + 弧形/平面标签（按层级调参）。 */
export function renderTerritories(
  svg: SvgSel,
  ctx: RegionLabelsCtx,
  territories: Territory[],
): void {
  const { canvasW, canvasH, darkBg, rough: rc, decor } = ctx
  const paper = decor === "paper"
  const terrG = svg.select("#territories")
  const terrLabelsG = svg.select("#territory-labels")
  terrG.selectAll("*").remove()
  terrLabelsG.selectAll("*").remove()

  // Access <defs> for arc paths; clean up old territory arcs
  const defs = svg.select("defs")
  defs.selectAll("path[id^='terr-arc-']").remove()

  if (territories.length === 0) return

  const isDense = territories.length > 15

  // Per-level rendering parameters
  const STROKE_WIDTH = [3.0, 2.2, 1.5, 1.0]
  const FILL_OP = darkBg
    ? [0.22, 0.15, 0.10, 0.06]
    : [0.15, 0.10, 0.07, 0.04]
  const LABEL_SIZE = [16, 13, 11, 10]
  const LABEL_OP = isDense
    ? [0.20, 0.12, 0.08, 0.06]
    : [0.35, 0.25, 0.20, 0.15]
  const LABEL_SPACING = ["3px", "1px", "0", "0"]

  const clamp = (level: number) => Math.min(level, 3)

  const canvasArea = canvasW * canvasH

  for (const terr of territories) {
    const li = clamp(terr.level)
    const pathData = polygonToPath(terr.polygon)

    const strokeColor = darkBg ? terr.color : "#8b7355"
    const fillColor = darkBg ? terr.color : "#c4a97d"

    // Detect large territories: hachure fill on big hulls creates
    // long diagonal lines that dominate the map. Stroke-only for those.
    let bMinX = Infinity, bMaxX = -Infinity, bMinY = Infinity, bMaxY = -Infinity
    for (const [px, py] of terr.polygon) {
      if (px < bMinX) bMinX = px
      if (px > bMaxX) bMaxX = px
      if (py < bMinY) bMinY = py
      if (py > bMaxY) bMaxY = py
    }
    const isLarge = (bMaxX - bMinX) * (bMaxY - bMinY) > canvasArea * 0.15
    // 退化领土：凸包占画布一半以上（稀疏点集扩边产生的巨型壳），
    // 画出来就是横跨全图的怪异大框——只留标签，不画形状
    const isDegenerate = (bMaxX - bMinX) * (bMaxY - bMinY) > canvasArea * 0.5

    // paper 模式（写实/小尺度书）：不画领土 hull——稀疏点集扩边后
    // 常变成横跨地图的怪异三角/菱形，层级信息由标签与层级树承担
    if (rc && !isDegenerate && !paper) {
      // Rough.js hand-drawn territory
      const node = rc.path(pathData, {
        roughness: 1.2,
        bowing: 1.0,
        seed: hashString(terr.name) % 100,
        stroke: strokeColor,
        strokeWidth: STROKE_WIDTH[li],
        fill: isLarge ? "none" : fillColor,
        fillStyle: "hachure",
        fillWeight: 0.6,
        hachureAngle: -41 + li * 30,
        hachureGap: isLarge ? 14 : 6 + li * 2,
      })
      node.style.opacity = String(isLarge ? FILL_OP[li] * 2 : FILL_OP[li] * 3)
      ;(terrG.node() as Element).appendChild(node)
    }

    // Label at centroid — curved arc for level 0-1, flat for deeper levels
    const centroid = polygonCentroid(terr.polygon)
    const [tcx, tcy] = centroid

    if (li <= 1 && terr.name.length >= 2) {
      // Compute territory horizontal span
      let tMinX = Infinity, tMaxX = -Infinity
      for (const [px] of terr.polygon) {
        if (px < tMinX) tMinX = px
        if (px > tMaxX) tMaxX = px
      }
      const tSpan = tMaxX - tMinX

      const tFontSize = LABEL_SIZE[li]
      const tLetterSpacing = li === 0 ? 10 : 4
      const tCharWidth = tFontSize + tLetterSpacing
      const tTextWidth = terr.name.length * tCharWidth
      const tArcWidth = Math.max(tTextWidth * 1.5, Math.min(tSpan * 0.7, 400))
      const tHalfArc = tArcWidth / 2

      const tBendDown = tcy < canvasH / 2
      const tSagitta = tArcWidth * 0.12 * (tBendDown ? 1 : -1)

      const tPathId = `terr-arc-${hashString(terr.name)}`
      const tStartX = tcx - tHalfArc
      const tEndX = tcx + tHalfArc
      const tControlY = tcy + tSagitta

      defs.append("path")
        .attr("id", tPathId)
        .attr("d", `M${tStartX},${tcy} Q${tcx},${tControlY} ${tEndX},${tcy}`)

      const tText = terrLabelsG
        .append("text")
        .attr("fill", darkBg ? terr.color : "#6b5c4a")
        .attr("opacity", LABEL_OP[li])
        .attr("font-size", `${tFontSize}px`)
        .attr("font-weight", "300")
        .attr("letter-spacing", `${tLetterSpacing}px`)
        .attr("filter", "url(#hand-drawn)")
        .style("pointer-events", "none")

      tText
        .append("textPath")
        .attr("startOffset", "50%")
        .attr("text-anchor", "middle")
        .text(terr.name)
        .each(function () {
          this.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", `#${tPathId}`)
          this.setAttribute("href", `#${tPathId}`)
        })
    } else {
      terrLabelsG
        .append("text")
        .attr("x", tcx)
        .attr("y", tcy)
        .attr("text-anchor", "middle")
        .attr("dominant-baseline", "central")
        .attr("fill", darkBg ? terr.color : "#6b5c4a")
        .attr("opacity", LABEL_OP[li])
        .attr("font-size", `${LABEL_SIZE[li]}px`)
        .attr("font-weight", "300")
        .attr("letter-spacing", LABEL_SPACING[li])
        .attr("filter", "url(#hand-drawn)")
        .style("pointer-events", "none")
        .text(terr.name)
    }
  }
}
