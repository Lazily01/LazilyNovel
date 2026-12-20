import {
  ALL_CATEGORIES,
  resolveCategoryColor,
  type GraphEdge,
} from "./graphTypes"

export interface CanvasPalette {
  surface: string
  surfaceSoft: string
  bg: string
  brand: string
  brandOn: string
  text: string
  textSoft: string
  textMute: string
  borderStrong: string
  halo: string
  categoryColors: Record<string, string>
}

export interface LabelRect {
  x1: number
  y1: number
  x2: number
  y2: number
}

export function edgeEndpoints(edge: GraphEdge): { source: string; target: string } {
  return {
    source: typeof edge.source === "string" ? edge.source : edge.source.id,
    target: typeof edge.target === "string" ? edge.target : edge.target.id,
  }
}

export function edgeKey(a: string, b: string): string {
  return a < b ? `${a}|${b}` : `${b}|${a}`
}

export function rectsOverlap(a: LabelRect, b: LabelRect): boolean {
  return a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1
}

export function readCanvasPalette(): CanvasPalette {
  if (typeof window === "undefined" || !document?.documentElement) {
    return {
      surface: "#fdfcf7",
      surfaceSoft: "#f4efe4",
      bg: "#f6f2e9",
      brand: "#8a5a32",
      brandOn: "#fdfcf7",
      text: "#23211d",
      textSoft: "#6b6557",
      textMute: "#7a7165",
      borderStrong: "#d5ccb6",
      halo: "rgba(138, 90, 50, 0.14)",
      categoryColors: Object.fromEntries(ALL_CATEGORIES.map((c) => [c, resolveCategoryColor(c)])),
    }
  }
  const style = getComputedStyle(document.documentElement)
  const val = (name: string, fallback: string) => style.getPropertyValue(name).trim() || fallback
  const categoryColors: Record<string, string> = {}
  for (const c of ALL_CATEGORIES) {
    categoryColors[c] = resolveCategoryColor(c, style)
  }
  return {
    surface: val("--c-surface", "#fdfcf7"),
    surfaceSoft: val("--c-surface-soft", "#f4efe4"),
    bg: val("--c-bg", "#f6f2e9"),
    brand: val("--c-brand", "#8a5a32"),
    brandOn: val("--c-brand-on", "#fdfcf7"),
    text: val("--c-text", "#23211d"),
    textSoft: val("--c-text-soft", "#6b6557"),
    textMute: val("--c-text-mute", "#7a7165"),
    borderStrong: val("--c-border-strong", "#d5ccb6"),
    halo: val("--viz-halo", "rgba(138, 90, 50, 0.14)"),
    categoryColors,
  }
}
