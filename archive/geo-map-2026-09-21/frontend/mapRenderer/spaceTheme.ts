/**
 * Space theme constants and rendering helpers for sci-fi novels.
 */

export const SPACE_THEME = {
  bg: '#0a0e1a',
  nodeFill: '#4fc3f7',
  nodeGlow: 'rgba(79, 195, 247, 0.3)',
  nodeStroke: 'rgba(79, 195, 247, 0.6)',
  routeColor: 'rgba(100, 181, 246, 0.4)',
  routeDash: [6, 8] as number[],
  labelColor: 'rgba(224, 224, 224, 0.9)',
  labelGlow: 'rgba(79, 195, 247, 0.5)',
  starDotColor: 'rgba(255, 255, 255, 0.3)',
  territoryFill: 'rgba(79, 195, 247, 0.06)',
  territoryStroke: 'rgba(79, 195, 247, 0.15)',
  typeColors: {
    world: '#ff9800',
    continent: '#ab47bc',
    kingdom: '#66bb6a',
    region: '#42a5f5',
    city: '#26c6da',
    site: '#78909c',
    building: '#8d6e63',
  } as Record<string, string>,
} as const

// ── SVG-compatible helpers for NovelMap (D3/SVG-based) ──────────

/** Glow radius by tier for SVG rendering */
const SVG_GLOW_RADIUS: Record<string, number> = {
  world: 20, continent: 15, kingdom: 10, region: 8, city: 6, site: 4, building: 0,
}

/** Get the space theme color for a tier */
export function getSpaceNodeColor(tier: string): string {
  return SPACE_THEME.typeColors[tier] || SPACE_THEME.nodeFill
}

/** Get the glow radius for a tier */
export function getSpaceGlowRadius(tier: string): number {
  return SVG_GLOW_RADIUS[tier] ?? 4
}

/**
 * Generate starfield SVG elements data (positions + radii + alphas).
 * Returns an array of star descriptors for SVG circle rendering.
 */
export function generateStarfield(
  width: number, height: number, seed = 42,
): Array<{ x: number; y: number; r: number; alpha: number }> {
  // Simple seeded PRNG (mulberry32)
  let s = seed | 0
  const rand = () => {
    s = (s + 0x6D2B79F5) | 0
    let t = Math.imul(s ^ (s >>> 15), 1 | s)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }

  const count = Math.min(400, Math.floor(width * height / 3000))
  const stars: Array<{ x: number; y: number; r: number; alpha: number }> = []
  for (let i = 0; i < count; i++) {
    stars.push({
      x: rand() * width,
      y: rand() * height,
      r: rand() * 1.5 + 0.3,
      alpha: rand() * 0.4 + 0.1,
    })
  }
  return stars
}
