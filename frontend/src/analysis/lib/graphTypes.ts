/**
 * 关系图共享类型与配色（从原 GraphPage/graphPage/constants.ts 迁入）。
 */
// ── 图数据类型 ──────────────────────────────

export interface GraphEdgeEvidence {
  chapter: number
  text: string
}

export interface GraphNode {
  id: string
  name: string
  type: string
  chapter_count: number
  first_chapter?: number
  org: string
  source?: string
  layer?: string
  importance_score?: number
  aliases?: string[]
  edit_status?: string
  x?: number
  y?: number
}

export interface GraphEdge {
  source: string | GraphNode
  target: string | GraphNode
  relation_type: string
  all_types?: string[]
  weight: number
  first_chapter?: number
  chapters: number[]
  category?: string
  sample_evidence?: string
  evidences?: GraphEdgeEvidence[]
}

// ── 组织配色 ────────────────────────────────

export const ORG_COLORS = [
  "#8a5a32", "#3f6b54", "#9c6f38", "#a64d4d", "#6e5a7a",
  "#4c727d", "#8d744a", "#a8383b", "#5c6d4f", "#7a7165",
]

// Category → mineral-ink color mapping (matches backend classify_relation_category)
export const CATEGORY_COLORS: Record<string, string> = {
  family: "#8a5a32",
  intimate: "#a64d4d",
  hierarchical: "#9c6f38",
  social: "#3f6b54",
  hostile: "#a8383b",
  other: "#7a7165",
}

const CATEGORY_CSS_VARS: Record<string, string> = {
  family: "--viz-kin",
  intimate: "--viz-bond",
  hierarchical: "--viz-hier",
  social: "--viz-ally",
  hostile: "--viz-foe",
  other: "--viz-neutral",
}

export const CATEGORY_LABELS: Record<string, string> = {
  family: "亲属",
  intimate: "挚交/纠葛",
  hierarchical: "主从",
  social: "同事/盟友",
  hostile: "敌对",
  other: "其他",
}

export const ALL_CATEGORIES = ["family", "intimate", "hierarchical", "social", "hostile", "other"]

export function categoryColor(category: string): string {
  return CATEGORY_COLORS[category] ?? "#7a7165"
}

export function resolveCategoryColor(category: string, style?: CSSStyleDeclaration): string {
  const varName = CATEGORY_CSS_VARS[category]
  if (varName && style) {
    const val = style.getPropertyValue(varName).trim()
    if (val) return val
  }
  return categoryColor(category)
}

// ── 最短路径 BFS ────────────────────────────

/**
 * BFS to find shortest path between two nodes in the graph.
 */
export function bfsPath(nodeIds: Set<string>, edges: GraphEdge[], startId: string, endId: string): string[] {
  if (startId === endId) return [startId]
  if (!nodeIds.has(startId) || !nodeIds.has(endId)) return []

  const adj = new Map<string, string[]>()
  for (const id of nodeIds) adj.set(id, [])
  for (const e of edges) {
    const src = typeof e.source === "string" ? e.source : e.source.id
    const tgt = typeof e.target === "string" ? e.target : e.target.id
    adj.get(src)?.push(tgt)
    adj.get(tgt)?.push(src)
  }

  const visited = new Set<string>([startId])
  const parent = new Map<string, string>()
  const queue = [startId]

  while (queue.length > 0) {
    const current = queue.shift()!
    for (const neighbor of adj.get(current) ?? []) {
      if (visited.has(neighbor)) continue
      visited.add(neighbor)
      parent.set(neighbor, current)
      if (neighbor === endId) {
        const path: string[] = []
        let node: string | undefined = endId
        while (node !== undefined) {
          path.unshift(node)
          node = parent.get(node)
        }
        return path
      }
      queue.push(neighbor)
    }
  }
  return []
}
