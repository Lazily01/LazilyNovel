// ── Shared constants & types for WorldStructureEditor ──

export const TIER_OPTIONS = [
  { value: "continent", label: "大洲" },
  { value: "region", label: "区域" },
  { value: "province", label: "省/路" },
  { value: "prefecture", label: "州/府" },
  { value: "city", label: "城市" },
  { value: "town", label: "城镇" },
  { value: "village", label: "村庄" },
  { value: "landmark", label: "地标" },
  { value: "building", label: "建筑" },
  { value: "room", label: "房间" },
  { value: "invalid", label: "❌ 无效地点" },
]

export const TIER_LABELS: Record<string, string> = Object.fromEntries(
  TIER_OPTIONS.map((t) => [t.value, t.label]),
)

export type TabId = "tree" | "portals" | "overrides"
