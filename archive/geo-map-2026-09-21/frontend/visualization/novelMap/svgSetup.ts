/**
 * SVG 初始化：创建画布、defs 滤镜、视口分组、d3-zoom、rough.js，
 * 以及暗色/太空主题的背景层。返回清理函数。
 */
import * as d3Selection from "d3-selection"
import * as d3Zoom from "d3-zoom"
import "d3-transition"
import rough from "roughjs"
import type { RoughSVG } from "roughjs/bin/svg"
import { generateStarfield } from "@/lib/mapRenderer/spaceTheme"
import { renderLayerAtmosphere } from "./atmosphere"
import { TIERS } from "./tiers"

export interface MapSvgRefs {
  svgRef: { current: SVGSVGElement | null }
  roughCanvasRef: { current: RoughSVG | null }
  zoomRef: { current: d3Zoom.ZoomBehavior<SVGSVGElement, unknown> | null }
  transformRef: { current: d3Zoom.ZoomTransform }
}

export interface MapSvgInitOptions {
  canvasW: number
  canvasH: number
  bgColor: string
  darkBg: boolean
  spaceThemeProp: boolean
  layoutMode: string
  layerType?: string
  /** paper = 写实/小尺度书：暖纸底 + 极淡晕影，去旧地图做旧感 */
  decor?: "terrain" | "paper"
  setCurrentScale: (k: number) => void
  setMapReady: (ready: boolean) => void
  clearPopup: () => void
}

/**
 * 初始化（或重建）地图 SVG。依赖参数变化时调用方应先清理再重跑，
 * 与原先的 useEffect 语义一致（同一 effect 内重建）。
 */
export function initMapSvg(
  containerEl: HTMLDivElement,
  refs: MapSvgRefs,
  opts: MapSvgInitOptions,
): () => void {
  const { svgRef, roughCanvasRef, zoomRef, transformRef } = refs
  const {
    canvasW, canvasH, bgColor, darkBg, spaceThemeProp, layoutMode, layerType, decor,
    setCurrentScale, setMapReady, clearPopup,
  } = opts

  const container = d3Selection.select(containerEl)
  container.selectAll("svg").remove()

  const svg = container
    .append("svg")
    .attr("class", "h-full w-full")
    .style("cursor", "grab")
    .style("user-select", "none")

  svgRef.current = svg.node()!

  // Defs for filters
  const defs = svg.append("defs")

  // Parchment noise filter
  const parchmentFilter = defs.append("filter").attr("id", "parchment-noise")
  parchmentFilter
    .append("feTurbulence")
    .attr("type", "fractalNoise")
    .attr("baseFrequency", "0.65")
    .attr("numOctaves", "4")
    .attr("stitchTiles", "stitch")
  parchmentFilter
    .append("feColorMatrix")
    .attr("type", "saturate")
    .attr("values", "0")
  parchmentFilter
    .append("feBlend")
    .attr("in", "SourceGraphic")
    .attr("mode", "multiply")

  // Parchment stain filter (low-frequency large-scale color variation)
  const stainFilter = defs.append("filter").attr("id", "parchment-stain")
  stainFilter
    .append("feTurbulence")
    .attr("type", "fractalNoise")
    .attr("baseFrequency", "0.003")
    .attr("numOctaves", "2")
    .attr("stitchTiles", "stitch")
  stainFilter
    .append("feColorMatrix")
    .attr("type", "saturate")
    .attr("values", "0")
  stainFilter
    .append("feBlend")
    .attr("in", "SourceGraphic")
    .attr("mode", "multiply")

  // Hand-drawn line filter (subtle roughness)
  const handDrawnFilter = defs.append("filter").attr("id", "hand-drawn")
  handDrawnFilter
    .append("feTurbulence")
    .attr("type", "turbulence")
    .attr("baseFrequency", "0.02")
    .attr("numOctaves", "3")
    .attr("result", "noise")
  handDrawnFilter
    .append("feDisplacementMap")
    .attr("in", "SourceGraphic")
    .attr("in2", "noise")
    .attr("scale", "6")
    .attr("xChannelSelector", "R")
    .attr("yChannelSelector", "G")

  // Vignette radial gradient
  const vignetteGrad = defs.append("radialGradient")
    .attr("id", "vignette")
    .attr("cx", "50%").attr("cy", "50%").attr("r", "65%")
  vignetteGrad.append("stop").attr("offset", "0%").attr("stop-color", "transparent")
  vignetteGrad.append("stop").attr("offset", "75%").attr("stop-color", "transparent")
  vignetteGrad.append("stop").attr("offset", "100%")
    .attr("stop-color", darkBg
      ? "rgba(0,0,0,0.7)"
      : decor === "paper" ? "rgba(10,8,5,0.14)" : "rgba(10,8,5,0.55)")

  // Viewport group (transformed by zoom)
  const viewport = svg.append("g").attr("id", "viewport")

  // Background
  viewport
    .append("rect")
    .attr("id", "bg")
    .attr("width", canvasW)
    .attr("height", canvasH)
    .attr("fill", bgColor)

  // Parchment texture overlay (only for light backgrounds)
  if (spaceThemeProp) {
    // Space theme: render starfield dots on dark background
    const starfieldG = viewport.append("g").attr("id", "starfield").style("pointer-events", "none")
    const stars = generateStarfield(canvasW, canvasH)
    for (const star of stars) {
      starfieldG.append("circle")
        .attr("cx", star.x)
        .attr("cy", star.y)
        .attr("r", star.r)
        .attr("fill", `rgba(255, 255, 255, ${star.alpha})`)
    }
  } else if (!darkBg) {
    viewport
      .append("rect")
      .attr("id", "bg-texture")
      .attr("width", canvasW)
      .attr("height", canvasH)
      .attr("filter", "url(#parchment-noise)")
      .attr("opacity", 0.10)
      .attr("fill", "#8b7355")

    // Large-scale parchment variation
    viewport
      .append("rect")
      .attr("id", "bg-stain")
      .attr("width", canvasW)
      .attr("height", canvasH)
      .attr("filter", "url(#parchment-stain)")
      .attr("opacity", 0.06)
      .attr("fill", "#6b5c4a")
  } else {
    // Layer-specific atmospheric textures for dark backgrounds
    const effectiveLayer = layoutMode === "hierarchy"
      ? "underground"
      : (layerType ?? "underground")
    renderLayerAtmosphere(viewport, defs, effectiveLayer, canvasW, canvasH)
  }

  // Terrain image placeholder
  viewport.append("g").attr("id", "terrain")
  viewport.append("g").attr("id", "coastline-ocean")
  viewport.append("g").attr("id", "shelf")
  viewport.append("g").attr("id", "coastline")
  viewport.append("g").attr("id", "rivers")
  viewport.append("g").attr("id", "roads")

  // Layer groups (Z-order)
  viewport.append("g").attr("id", "regions")
  viewport.append("g").attr("id", "region-labels")
  viewport.append("g").attr("id", "territories")
  viewport.append("g").attr("id", "territory-labels")
  viewport.append("g").attr("id", "trajectory")
  viewport.append("g").attr("id", "overview-dots")

  for (const tier of TIERS) {
    viewport.append("g").attr("id", `locations-${tier}`).attr("class", `tier-${tier}`)
  }

  viewport.append("g").attr("id", "portals")
  viewport.append("g").attr("id", "conflict-markers")
  viewport.append("g").attr("id", "focus-overlay")

  // Setup d3-zoom
  const zoom = d3Zoom
    .zoom<SVGSVGElement, unknown>()
    .scaleExtent([0.2, 10])
    .on("zoom", (event: d3Zoom.D3ZoomEvent<SVGSVGElement, unknown>) => {
      viewport.attr("transform", event.transform.toString())
      transformRef.current = event.transform
      setCurrentScale(event.transform.k)
    })

  svg.call(zoom)
  svg.on("dblclick.zoom", null) // disable double-click zoom
  zoomRef.current = zoom

  // Initialize rough.js canvas
  roughCanvasRef.current = rough.svg(svg.node()!)

  // Vignette overlay (outside viewport, fixed position — not affected by zoom)
  svg.append("rect")
    .attr("id", "vignette-overlay")
    .attr("width", "100%")
    .attr("height", "100%")
    .attr("fill", "url(#vignette)")
    .style("pointer-events", "none")
    .style("opacity", darkBg ? "0.3" : decor === "paper" ? "0.4" : "0.5")

  setMapReady(true)

  return () => {
    container.selectAll("svg").remove()
    svgRef.current = null
    roughCanvasRef.current = null
    zoomRef.current = null
    setMapReady(false)
    clearPopup()
  }
}
