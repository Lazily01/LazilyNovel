import { useCallback, useEffect, useMemo, useState } from "react"
import type { OverrideType, WorldStructureData, WorldStructureOverride } from "@/api/types"
import { cn } from "@/lib/utils"
import { TIER_LABELS } from "./constants"
import DetailPanel from "./DetailPanel"

export interface TreeNode {
  name: string
  depth: number
  tier: string
  childCount: number
  hasChildren: boolean
  isExpanded: boolean
  isOverridden: boolean
  matchesSearch: boolean
}

export interface PendingChange {
  type: OverrideType
  key: string
  json: Record<string, unknown>
}

export type FieldName = "parent" | "region" | "layer" | "tier"

interface Props {
  ws: WorldStructureData
  search: string
  selectedLocation: string | null
  overriddenKeys: Set<string>
  pendingChanges: Map<string, PendingChange>
  onSelect: (name: string | null) => void
  onFieldChange: (locName: string, field: FieldName, value: string) => void
  overrides: WorldStructureOverride[]
  onDeleteOverride: (id: number) => void
  hideDetail?: boolean
}

export default function LocationTreeTab({
  ws,
  search,
  selectedLocation,
  overriddenKeys,
  pendingChanges,
  onSelect,
  onFieldChange,
  overrides,
  onDeleteOverride,
  hideDetail,
}: Props) {
  const [expandedNodes, setExpandedNodes] = useState<Set<string>>(new Set())
  const [initialized, setInitialized] = useState(false)

  // Build tree structure (with cycle detection)
  const { roots, childrenMap, allNames, safeParents } = useMemo(() => {
    const rawParents = ws.location_parents ?? {}
    const tiers = ws.location_tiers ?? {}

    // Copy parents and break any cycles so the tree is acyclic
    const parents: Record<string, string> = { ...rawParents }
    const checked = new Set<string>()
    for (const start of Object.keys(parents)) {
      if (checked.has(start)) continue
      const visited = new Set<string>()
      let node: string | undefined = start
      while (node && parents[node] && !visited.has(node)) {
        visited.add(node)
        node = parents[node]
      }
      if (node && visited.has(node)) {
        // Cycle detected — break the edge FROM node to its parent
        delete parents[node]
      }
      for (const v of visited) checked.add(v)
    }

    const allNames = new Set([
      ...Object.keys(parents),
      ...Object.values(parents),
      ...Object.keys(rawParents),
      ...Object.values(rawParents),
      ...Object.keys(tiers),
    ])

    const childrenMap = new Map<string, string[]>()
    for (const [child, parent] of Object.entries(parents)) {
      const children = childrenMap.get(parent) ?? []
      children.push(child)
      childrenMap.set(parent, children)
    }
    for (const [, children] of childrenMap) children.sort()

    const childSet = new Set(Object.keys(parents))
    const roots = [...allNames].filter((n) => !childSet.has(n)).sort()

    return { roots, childrenMap, allNames, safeParents: parents }
  }, [ws])

  // Default expand: roots + first 2 levels for a nested appearance
  useEffect(() => {
    if (initialized || roots.length === 0) return
    const defaultExpanded = new Set<string>()
    for (const root of roots) {
      defaultExpanded.add(root)
      // Also expand depth-1 children
      for (const child of childrenMap.get(root) ?? []) {
        defaultExpanded.add(child)
      }
    }
    setExpandedNodes(defaultExpanded)
    setInitialized(true)
  }, [roots, childrenMap, initialized])

  // Search: find matching nodes + their ancestors
  const searchMatchedNodes = useMemo(() => {
    if (!search.trim()) return null
    const q = search.toLowerCase()
    const matched = new Set<string>()
    const ancestors = new Set<string>()

    for (const name of allNames) {
      if (name.toLowerCase().includes(q)) {
        matched.add(name)
        // Walk up to root (using cycle-safe parents)
        let cur = name
        const walked = new Set<string>()
        while (safeParents[cur] && !walked.has(cur)) {
          walked.add(cur)
          ancestors.add(safeParents[cur])
          cur = safeParents[cur]
        }
      }
    }
    return { matched, ancestors }
  }, [search, allNames, safeParents])

  // Flatten visible tree nodes
  const treeNodes = useMemo(() => {
    const tiers = ws.location_tiers ?? {}
    const result: TreeNode[] = []
    const visited = new Set<string>()
    const isSearching = searchMatchedNodes !== null

    const dfs = (name: string, depth: number) => {
      if (visited.has(name)) return
      visited.add(name)

      const children = childrenMap.get(name) ?? []
      const isOverridden =
        overriddenKeys.has(`location_parent:${name}`) ||
        overriddenKeys.has(`location_region:${name}`) ||
        overriddenKeys.has(`location_tier:${name}`)
      const matchesSearch = isSearching
        ? searchMatchedNodes!.matched.has(name) || searchMatchedNodes!.ancestors.has(name)
        : true

      if (!matchesSearch) return

      const isExpanded = isSearching
        ? searchMatchedNodes!.ancestors.has(name) || searchMatchedNodes!.matched.has(name)
        : expandedNodes.has(name)

      result.push({
        name,
        depth,
        tier: tiers[name] ?? "",
        childCount: children.length,
        hasChildren: children.length > 0,
        isExpanded,
        isOverridden,
        matchesSearch: isSearching ? searchMatchedNodes!.matched.has(name) : false,
      })

      if (isExpanded) {
        for (const child of children) {
          dfs(child, depth + 1)
        }
      }
    }

    for (const root of roots) dfs(root, 0)

    // Add true orphans (no parent in the tree) — skip nodes hidden under collapsed parents
    for (const name of allNames) {
      if (!visited.has(name)) {
        const parent = safeParents[name]
        if (parent && allNames.has(parent)) continue // hidden under a collapsed parent
        dfs(name, 0)
      }
    }

    return result
  }, [roots, childrenMap, allNames, safeParents, expandedNodes, ws.location_tiers, overriddenKeys, searchMatchedNodes])

  const toggleExpand = useCallback((name: string) => {
    setExpandedNodes((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })
  }, [])

  return (
    <>
      {/* Tree browser */}
      <div className="flex-1 overflow-y-auto">
        {treeNodes.length === 0 && (
          <p className="text-muted-foreground text-xs text-center py-8">
            {search ? "无匹配结果" : "暂无地点数据"}
          </p>
        )}
        {treeNodes.map((node) => (
          <div
            key={node.name}
            className={cn(
              "flex items-center gap-1 py-1 pr-3 hover:bg-muted/40 cursor-pointer transition-colors text-xs",
              selectedLocation === node.name && "bg-primary/10 text-primary",
              node.matchesSearch && "font-medium",
            )}
            style={{ paddingLeft: `${node.depth * 16 + 8}px` }}
            onClick={() => onSelect(node.name)}
          >
            {node.hasChildren ? (
              <button
                className="w-4 text-muted-foreground hover:text-foreground flex-shrink-0"
                onClick={(e) => { e.stopPropagation(); toggleExpand(node.name) }}
              >
                {node.isExpanded ? "▾" : "▸"}
              </button>
            ) : (
              <span className="w-4 flex-shrink-0" />
            )}
            {node.isOverridden && (
              <span className="size-1.5 rounded-full bg-amber-500 flex-shrink-0" />
            )}
            <span className={cn("truncate flex-1", node.tier === "invalid" && "line-through text-muted-foreground/50")}>{node.name}</span>
            {node.childCount > 0 && (
              <span className="text-[10px] text-muted-foreground flex-shrink-0">
                {node.childCount}
              </span>
            )}
            {node.tier && (
              <span className="text-[10px] text-muted-foreground bg-muted px-1 rounded flex-shrink-0">
                {TIER_LABELS[node.tier] ?? node.tier}
              </span>
            )}
          </div>
        ))}
      </div>

      {/* Detail panel (inline, only when right panel is NOT showing it) */}
      {selectedLocation && !hideDetail && (
        <DetailPanel
          locationName={selectedLocation}
          ws={ws}
          pendingChanges={pendingChanges}
          overrides={overrides}
          onFieldChange={onFieldChange}
          onDeleteOverride={onDeleteOverride}
          onClose={() => onSelect(null)}
        />
      )}
    </>
  )
}
