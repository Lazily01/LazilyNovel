/**
 * 地点层级（tier）常量与缩放可见性计算。
 * 供 NovelMap 渲染层与缩放指示器共用。
 */

// 各 tier 出现的最低缩放倍数（D3 scale 阈值）
export const TIER_MIN_SCALE: Record<string, number> = {
  continent: 0.3,
  kingdom: 0.5,
  region: 0.8,
  city: 1.2,
  site: 2.0,
  building: 3.0,
}

// tier 优先级权重（越大越重要，标签避让排序用）
export const TIER_WEIGHT: Record<string, number> = {
  continent: 6,
  kingdom: 5,
  region: 4,
  city: 3,
  site: 2,
  building: 1,
}

export const TIER_TEXT_SIZE: Record<string, number> = {
  continent: 26,
  kingdom: 20,
  region: 14,
  city: 11,
  site: 9,
  building: 8,
}

export const TIER_ICON_SIZE: Record<string, number> = {
  continent: 40,
  kingdom: 30,
  region: 24,
  city: 18,
  site: 14,
  building: 10,
}

export const TIER_DOT_RADIUS: Record<string, number> = {
  continent: 5,
  kingdom: 4.5,
  region: 4,
  city: 3,
  site: 2.5,
  building: 2,
}

export const TIER_FONT_WEIGHT: Record<string, number> = {
  continent: 700,
  kingdom: 600,
  region: 400,
  city: 400,
  site: 400,
  building: 400,
}

export const TIERS = ["continent", "kingdom", "region", "city", "site", "building"] as const

export const TIER_LABELS: Record<string, string> = {
  continent: "大洲",
  kingdom: "国",
  region: "区域",
  city: "城镇",
  site: "地点",
  building: "建筑",
}

/** 当前缩放下可见的层级（用于左下角缩指示文字）。 */
export function getVisibleTiers(scale: number, scaleDivisor = 1): string {
  const visible = TIERS.filter((t) => scale >= (TIER_MIN_SCALE[t] ?? 99) / scaleDivisor)
  if (visible.length === 0) return ""
  return visible.map((t) => TIER_LABELS[t] ?? t).join("/")
}
