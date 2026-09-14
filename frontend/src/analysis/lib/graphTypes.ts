/**
 * 关系图共享类型与配色（从原 GraphPage/graphPage/constants.ts 迁入）。
 */
// ── 图数据类型 ──────────────────────────────

export interface GraphNode {
  id: string
  name: string
  type: string
  chapter_count: number
  org: string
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
  chapters: number[]
  category?: string
}

// ── 组织配色 ────────────────────────────────

// Color palette for organizations
export const ORG_COLORS = [
  "#3b82f6", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6",
  "#ec4899", "#06b6d4", "#84cc16", "#f97316", "#6366f1",
]

// Category → color mapping (matches backend classify_relation_category)
export const CATEGORY_COLORS: Record<string, string> = {
  family: "#f59e0b",
  intimate: "#ec4899",
  hierarchical: "#8b5cf6",
  social: "#10b981",
  hostile: "#ef4444",
  other: "#6b7280",
}

export const CATEGORY_LABELS: Record<string, string> = {
  family: "亲属",
  intimate: "亲密",
  hierarchical: "主从",
  social: "友好",
  hostile: "敌对",
  other: "其他",
}

export const ALL_CATEGORIES = ["family", "intimate", "hierarchical", "social", "hostile", "other"]

export function categoryColor(category: string): string {
  return CATEGORY_COLORS[category] ?? "#6b7280"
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
