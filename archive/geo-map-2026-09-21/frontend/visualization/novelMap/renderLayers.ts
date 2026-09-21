/**
 * 底图图层渲染：地形图占位、地形提示符号、河流（rough.js）、道路网络。
 * 每个函数只负责一个 SVG 分组，调用前由组件确认 svg 已就绪。
 */
import * as d3Selection from "d3-selection"
import type { RoughSVG } from "roughjs/bin/svg"
import { SPACE_THEME } from "@/lib/mapRenderer/spaceTheme"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface BaseLayerCtx {
  canvasW: number
  canvasH: number
  darkBg: boolean
  spaceTheme: boolean
  rough: RoughSVG | null
}

/** 地形底图（Whittaker biome PNG），作为 terrain 分组最底层。 */
export function renderTerrainImage(
  svg: SvgSel,
  ctx: BaseLayerCtx,
  terrainUrl: string,
): void {
  const terrainG = svg.select("#terrain")
  // Remove previous terrain image if any (keep hint symbols via class check)
  terrainG.selectAll("image.terrain-img").remove()

  // Higher opacity on dark backgrounds where colors get washed out
  const terrainOpacity = ctx.darkBg ? 0.55 : 0.40

  // Insert terrain PNG as first child (below terrain hint symbols)
  terrainG
    .insert("image", ":first-child")
    .attr("class", "terrain-img")
    .attr("href", terrainUrl)
    .attr("x", 0)
    .attr("y", 0)
    .attr("width", ctx.canvasW)
    .attr("height", ctx.canvasH)
    .attr("opacity", terrainOpacity)
    .attr("preserveAspectRatio", "none")
    .style("pointer-events", "none")
}

/** 地形提示符号（generateTerrainHints 产出）。 */
export function renderTerrainHints(
  svg: SvgSel,
  hints: { symbolDefs: { id: string; viewBox: string; pathData: string; strokeOnly?: boolean }[]; hints: { symbolId: string; x: number; y: number; size: number; opacity: number; rotation: number; color: string }[] },
): void {
  const terrainG = svg.select("#terrain")
  terrainG.selectAll("use").remove()

  const { symbolDefs, hints: hintItems } = hints
  if (hintItems.length === 0) return

  // Add symbol definitions to <defs>
  const defs = svg.select("defs")
  // Remove old terrain symbols before adding new ones
  defs.selectAll("symbol[id^='terrain-']").remove()

  for (const def of symbolDefs) {
    const sym = defs
      .append("symbol")
      .attr("id", def.id)
      .attr("viewBox", def.viewBox)
    sym.html(def.pathData)
  }

  // Render <use> elements into #terrain group
  for (const hint of hintItems) {
    const def = symbolDefs.find((d) => d.id === hint.symbolId)
    const sz = hint.size
    const useEl = terrainG
      .append("use")
      .attr("href", `#${hint.symbolId}`)
      .attr("x", hint.x - sz / 2)
      .attr("y", hint.y - sz / 2)
      .attr("width", sz)
      .attr("height", sz)
      .attr("opacity", hint.opacity)
      .attr(
        "transform",
        `rotate(${hint.rotation}, ${hint.x}, ${hint.y})`,
      )
      .style("pointer-events", "none")

    if (def?.strokeOnly) {
      useEl
        .attr("fill", "none")
        .attr("stroke", hint.color)
        .attr("stroke-width", 1.2 + sz / 20)
    } else {
      useEl.attr("fill", hint.color)
    }
  }
}

/** 河流（rough.js 手绘平滑贝塞尔）。 */
export function renderRivers(
  svg: SvgSel,
  ctx: BaseLayerCtx,
  rivers: { points: number[][]; width: number }[],
): void {
  const riversG = svg.select("#rivers")
  riversG.selectAll("*").remove()

  if (!rivers || rivers.length === 0) return
  const rc = ctx.rough
  if (!rc) return

  const riverColor = ctx.darkBg
    ? "rgba(126,184,216,0.65)"
    : "rgba(80,120,155,0.65)"

  for (const river of rivers) {
    if (river.points.length < 2) continue
    const pts = river.points
    // Build smooth quadratic bezier path (matching demo)
    let d = `M ${pts[0][0]} ${pts[0][1]}`
    for (let i = 1; i < pts.length - 1; i++) {
      const xc = (pts[i][0] + pts[i + 1][0]) / 2
      const yc = (pts[i][1] + pts[i + 1][1]) / 2
      d += ` Q ${pts[i][0]} ${pts[i][1]} ${xc} ${yc}`
    }
    d += ` L ${pts[pts.length - 1][0]} ${pts[pts.length - 1][1]}`

    const node = rc.path(d, {
      roughness: 0.8,
      bowing: 2.0,
      seed: 42,
      stroke: riverColor,
      strokeWidth: river.width * 1.5,
      fill: "none",
    })
    node.style.pointerEvents = "none"
    ;(riversG.node() as Element).appendChild(node)
  }
}

/** 道路网络（普通 SVG 虚线，roughjs 会产生过多 DOM 导致缩放卡顿）。 */
export function renderRoads(
  svg: SvgSel,
  ctx: BaseLayerCtx,
  roads: { from: string; to: string; points: number[][] }[],
): void {
  const roadsG = svg.select("#roads")
  roadsG.selectAll("*").remove()

  if (!roads || roads.length === 0) return

  const roadColor = ctx.spaceTheme
    ? SPACE_THEME.routeColor
    : ctx.darkBg
      ? "rgba(160,140,100,0.30)"
      : "rgba(120,100,60,0.30)"
  const roadDash = ctx.spaceTheme ? "6,8" : "4,3"
  const roadWidth = ctx.spaceTheme ? 1.5 : 1

  // Use simple SVG paths instead of roughjs for performance
  // (roughjs creates multiple DOM elements per road, causing zoom lag)
  for (const road of roads) {
    if (road.points.length < 2) continue
    const [x0, y0] = road.points[0]
    const [x1, y1] = road.points[road.points.length - 1]
    const line = roadsG
      .append("line")
      .attr("x1", x0)
      .attr("y1", y0)
      .attr("x2", x1)
      .attr("y2", y1)
      .attr("stroke", roadColor)
      .attr("stroke-width", roadWidth)
      .attr("stroke-dasharray", roadDash)
      .attr("vector-effect", "non-scaling-stroke")
      .style("pointer-events", "none")
    // Space theme glow effect via SVG filter
    if (ctx.spaceTheme) {
      line.style("filter", "drop-shadow(0 0 4px rgba(100, 181, 246, 0.5))")
    }
  }
}
