/**
 * 海岸线渲染：多岛陆地块（landmasses）优先，无陆地块时回退凸包海岸线。
 * ocean 填充（evenodd 挖洞）+ shelf 等高线 + 海岸线描边（rough.js）。
 */
import * as d3Selection from "d3-selection"
import type { RoughSVG } from "roughjs/bin/svg"
import type { Landmass, MapLayoutItem } from "@/api/types"
import {
  convexHull,
  expandHull,
  distortCoastline,
  coastlineToPath,
  type Point as CoastPoint,
} from "@/lib/coastlineGenerator"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface CoastlineCtx {
  canvasW: number
  canvasH: number
  darkBg: boolean
  rough: RoughSVG | null
  landmasses?: Landmass[]
  shelves?: [number, number][][]
  layout: MapLayoutItem[]
  /** unfiltered layout（凸包回退用，保证海岸线稳定） */
  allLayout?: MapLayoutItem[]
  /** paper 模式（写实书）：跳过凸包兜底海岸线，不画假海 */
  decor?: "terrain" | "paper"
}

/** 坐标数组 → SVG path（可选倒序，洞走反向使 evenodd 生效）。 */
function toPathD(pts: [number, number][], reverse = false): string {
  const ordered = reverse ? [...pts].reverse() : pts
  return ordered.map((p, i) => `${i === 0 ? "M" : "L"} ${p[0]},${p[1]}`).join(" ") + " Z"
}

export function renderCoastline(svg: SvgSel, ctx: CoastlineCtx): void {
  const oceanG = svg.select("#coastline-ocean")
  const shelfG = svg.select("#shelf")
  const coastG = svg.select("#coastline")
  oceanG.selectAll("*").remove()
  shelfG.selectAll("*").remove()
  coastG.selectAll("*").remove()

  const rc = ctx.rough
  if (!rc) return
  const { canvasW, canvasH, darkBg, landmasses, shelves } = ctx

  if (landmasses && landmasses.length > 0) {
    // ── New: multi-island landmass rendering ──

    // Build ocean fill path (canvas rect + all coastlines as holes, evenodd)
    let oceanPathD = `M 0 0 L ${canvasW} 0 L ${canvasW} ${canvasH} L 0 ${canvasH} Z`
    for (const lm of landmasses) {
      oceanPathD += " " + toPathD(lm.coastline)
      // Add holes as "un-holes" in the ocean (they should be ocean)
      for (const hole of lm.holes) {
        oceanPathD += " " + toPathD(hole, true)
      }
    }

    oceanG
      .append("path")
      .attr("d", oceanPathD)
      .attr("fill", darkBg ? "rgba(30,50,80,0.35)" : "rgba(140,170,195,0.30)")
      .attr("fill-rule", "evenodd")
      .style("pointer-events", "none")

    // Render shelf contours (dashed, subtle)
    if (shelves) {
      for (const shelfPts of shelves) {
        // Only render shelf for larger areas
        const shelfPathD = toPathD(shelfPts as [number, number][])
        const shelfNode = rc.path(shelfPathD, {
          roughness: 2.0,
          bowing: 0.5,
          seed: 42,
          stroke: darkBg ? "rgba(80,110,140,0.12)" : "rgba(107,91,62,0.12)",
          strokeWidth: 0.5,
          fill: "none",
        })
        shelfNode.style.pointerEvents = "none"
        ;(shelfG.node() as Element).appendChild(shelfNode)
      }
    }

    // Render coastline borders per landmass
    for (const lm of landmasses) {
      const coastPathD = toPathD(lm.coastline)
      const coastNode = rc.path(coastPathD, {
        roughness: 1.5,
        bowing: 1.0,
        seed: 42,
        stroke: darkBg ? "rgba(100,130,160,0.4)" : "#6B5B3E",
        strokeWidth: 1.2,
        fill: "none",
      })
      coastNode.style.pointerEvents = "none"
      // Non-scaling stroke: constant width regardless of zoom level
      coastNode.querySelectorAll("path").forEach((p) => {
        p.setAttribute("vector-effect", "non-scaling-stroke")
      })
      ;(coastG.node() as Element).appendChild(coastNode)

      // Render hole borders (inner seas/lakes)
      for (const hole of lm.holes) {
        const holePathD = toPathD(hole)
        const holeNode = rc.path(holePathD, {
          roughness: 1.5,
          bowing: 1.0,
          seed: 43,
          stroke: darkBg ? "rgba(80,110,140,0.35)" : "rgba(107,91,62,0.6)",
          strokeWidth: 1,
          fill: "none",
        })
        holeNode.style.pointerEvents = "none"
        holeNode.querySelectorAll("path").forEach((p) => {
          p.setAttribute("vector-effect", "non-scaling-stroke")
        })
        ;(coastG.node() as Element).appendChild(holeNode)
      }
    }
  } else {
    // paper 模式（写实书）：没有真实陆地块数据时不画凸包假海岸线，
    // 灰底"海" + 米色大色块对写实小说是纯噪音
    if (ctx.decor === "paper") return

    // ── Fallback: convex hull coastline (backward compat) ──
    const stableLayout = ctx.allLayout ?? ctx.layout
    const allPoints: CoastPoint[] = stableLayout
      .filter((item) => !item.is_portal)
      .map((item) => [item.x, item.y] as CoastPoint)
    if (allPoints.length < 3) return

    const hull = convexHull(allPoints)
    const expanded = expandHull(hull, Math.min(canvasW, canvasH) * 0.08)
    const noisy = distortCoastline(expanded, 42)
    const pathD = coastlineToPath(noisy)

    const oceanPath = `M 0 0 L ${canvasW} 0 L ${canvasW} ${canvasH} L 0 ${canvasH} Z ${pathD}`
    oceanG
      .append("path")
      .attr("d", oceanPath)
      .attr("fill", darkBg ? "rgba(30,50,80,0.35)" : "rgba(140,170,195,0.30)")
      .attr("fill-rule", "evenodd")
      .style("pointer-events", "none")

    const coastNode = rc.path(pathD, {
      roughness: 1.5,
      bowing: 1.0,
      seed: 42,
      stroke: darkBg ? "rgba(100,130,160,0.4)" : "#6B5B3E",
      strokeWidth: 2,
      fill: "none",
    })
    coastNode.style.pointerEvents = "none"
    ;(coastG.node() as Element).appendChild(coastNode)
  }
}
