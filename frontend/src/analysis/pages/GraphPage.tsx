import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import ForceGraph2D, { type ForceGraphMethods } from "react-force-graph-2d"
import { fetchGraphData } from "@/api/client"
import { trackEvent } from "@/lib/tracker"
import { recordTabVisit } from "@/lib/tabTracking"
import { useChapterRangeStore } from "@/stores/chapterRangeStore"
import { useEntityCardStore } from "@/stores/entityCardStore"
import { VisualizationLayout } from "@/components/visualization/VisualizationLayout"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"
import {
  ORG_COLORS,
  CATEGORY_COLORS,
  CATEGORY_LABELS,
  ALL_CATEGORIES,
  categoryColor,
  bfsPath,
  type GraphNode,
  type GraphEdge,
} from "./graphPage/constants"

export default function GraphPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const { chapterStart, chapterEnd, setAnalyzedRange } = useChapterRangeStore()
  const openEntityCard = useEntityCardStore((s) => s.openCard)

  const [nodes, setNodes] = useState<GraphNode[]>([])
  const [edges, setEdges] = useState<GraphEdge[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [hoverNode, setHoverNode] = useState<string | null>(null)
  const [categoryCounts, setCategoryCounts] = useState<Record<string, number>>({})

  // Filters
  const [minChapters, setMinChapters] = useState(1)
  const [minEdgeWeight, setMinEdgeWeight] = useState(1)
  const [maxEdgeWeight, setMaxEdgeWeight] = useState(1)
  const [showFilters, setShowFilters] = useState(false)
  // Category filter — all enabled by default
  const [hiddenCategories, setHiddenCategories] = useState<Set<string>>(new Set())

  // Path finding state
  const [pathStart, setPathStart] = useState<string | null>(null)
  const [pathNodes, setPathNodes] = useState<Set<string>>(new Set())
  const [pathEdges, setPathEdges] = useState<Set<string>>(new Set())
  const [pathSearchA, setPathSearchA] = useState("")
  const [pathSearchB, setPathSearchB] = useState("")
  const [showPathPanel, setShowPathPanel] = useState(false)
  const [pathInfo, setPathInfo] = useState<string[]>([])
  const [pathSteps, setPathSteps] = useState<{ from: string; to: string; relType: string; category: string }[]>([])

  // Debounced filter values — slider UI updates immediately, graph filtering lags 150ms
  const [debouncedMinChapters, setDebouncedMinChapters] = useState(minChapters)
  const [debouncedMinEdgeWeight, setDebouncedMinEdgeWeight] = useState(minEdgeWeight)

  useEffect(() => { recordTabVisit("graph") }, [])

  useEffect(() => {
    const t = setTimeout(() => setDebouncedMinChapters(minChapters), 150)
    return () => clearTimeout(t)
  }, [minChapters])

  useEffect(() => {
    const t = setTimeout(() => setDebouncedMinEdgeWeight(minEdgeWeight), 150)
    return () => clearTimeout(t)
  }, [minEdgeWeight])

  const toggleCategory = useCallback((cat: string) => {
    setHiddenCategories((prev) => {
      const next = new Set(prev)
      if (next.has(cat)) next.delete(cat)
      else next.add(cat)
      return next
    })
  }, [])

  const graphRef = useRef<ForceGraphMethods<GraphNode, GraphEdge>>(undefined)
  const containerRef = useRef<HTMLDivElement>(null)
  const [dimensions, setDimensions] = useState({ width: 800, height: 600 })

  // Label collision detection state
  const labelRectsRef = useRef<{ x: number; y: number; w: number; h: number }[]>([])
  const lastFrameRef = useRef(0)

  // Dark mode detection
  const isDarkRef = useRef(false)
  useEffect(() => {
    const check = () => { isDarkRef.current = document.documentElement.classList.contains("dark") }
    check()
    const obs = new MutationObserver(check)
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] })
    return () => obs.disconnect()
  }, [])

  // Resize observer
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const obs = new ResizeObserver((entries) => {
      const { width, height } = entries[0].contentRect
      setDimensions({ width, height })
    })
    obs.observe(el)
    return () => obs.disconnect()
  }, [])

  // Load data
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    trackEvent("view_graph")

    fetchGraphData(novelId, chapterStart, chapterEnd)
      .then((data) => {
        if (cancelled) return
        const range = data.analyzed_range as number[]
        if (range && range[0] > 0) {
          setAnalyzedRange(range[0], range[1])
        }
        setNodes((data.nodes as GraphNode[]) ?? [])
        setEdges((data.edges as GraphEdge[]) ?? [])
        setCategoryCounts((data.category_counts as Record<string, number>) ?? {})
        // Apply smart defaults from backend
        const suggested = (data.suggested_min_edge_weight as number) ?? 1
        const maxW = (data.max_edge_weight as number) ?? 1
        setMinEdgeWeight(suggested)
        setMaxEdgeWeight(maxW)
        // Auto-set minChapters for very large graphs
        const nodeCount = (data.nodes as GraphNode[])?.length ?? 0
        if (nodeCount > 200) setMinChapters(3)
        else if (nodeCount > 100) setMinChapters(2)
        else setMinChapters(1)
      })
      .catch(() => {
        if (!cancelled) setError("加载失败，请重试")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd, setAnalyzedRange])

  // Org -> color mapping
  const orgColorMap = useMemo(() => {
    const orgs = [...new Set(nodes.map((n) => n.org).filter(Boolean))]
    const map = new Map<string, string>()
    orgs.forEach((org, i) => map.set(org, ORG_COLORS[i % ORG_COLORS.length]))
    return map
  }, [nodes])

  // Filter nodes AND edges (uses debounced values to avoid per-frame recomputation during slider drag)
  const { filteredNodes, filteredEdges, filteredNodeIds, degreeMap } = useMemo(() => {
    const chapterFiltered = nodes.filter((n) => n.chapter_count >= debouncedMinChapters)
    const chapterIds = new Set(chapterFiltered.map((n) => n.id))

    // Filter edges by node presence, edge weight, AND category
    const validEdges = edges.filter((e) => {
      if (e.weight < debouncedMinEdgeWeight) return false
      if (e.category && hiddenCategories.has(e.category)) return false
      const src = typeof e.source === "string" ? e.source : e.source.id
      const tgt = typeof e.target === "string" ? e.target : e.target.id
      return chapterIds.has(src) && chapterIds.has(tgt)
    })

    // Compute degree
    const deg = new Map<string, number>()
    for (const e of validEdges) {
      const src = typeof e.source === "string" ? e.source : e.source.id
      const tgt = typeof e.target === "string" ? e.target : e.target.id
      deg.set(src, (deg.get(src) || 0) + 1)
      deg.set(tgt, (deg.get(tgt) || 0) + 1)
    }

    // Remove degree-0 nodes
    const connected = chapterFiltered.filter((n) => (deg.get(n.id) || 0) > 0)
    const connectedIds = new Set(connected.map((n) => n.id))

    return {
      filteredNodes: connected,
      filteredEdges: validEdges.filter((e) => {
        const src = typeof e.source === "string" ? e.source : e.source.id
        const tgt = typeof e.target === "string" ? e.target : e.target.id
        return connectedIds.has(src) && connectedIds.has(tgt)
      }),
      filteredNodeIds: connectedIds,
      degreeMap: deg,
    }
  }, [nodes, edges, debouncedMinChapters, debouncedMinEdgeWeight, hiddenCategories])

  // Highlight connected nodes on hover
  const connectedNodes = useMemo(() => {
    if (!hoverNode) return new Set<string>()
    const connected = new Set<string>([hoverNode])
    for (const e of filteredEdges) {
      const src = typeof e.source === "string" ? e.source : e.source.id
      const tgt = typeof e.target === "string" ? e.target : e.target.id
      if (src === hoverNode) connected.add(tgt)
      if (tgt === hoverNode) connected.add(src)
    }
    return connected
  }, [hoverNode, filteredEdges])

  // Build edge key helper
  const edgeKey = useCallback((e: GraphEdge) => {
    const src = typeof e.source === "string" ? e.source : e.source.id
    const tgt = typeof e.target === "string" ? e.target : e.target.id
    return `${src}--${tgt}`
  }, [])

  // Run path finding
  const findPath = useCallback((startId: string, endId: string) => {
    const path = bfsPath(filteredNodeIds, filteredEdges, startId, endId)
    if (path.length === 0) {
      setPathNodes(new Set())
      setPathEdges(new Set())
      setPathInfo([])
      setPathSteps([])
      return
    }

    const pNodes = new Set(path)
    const pEdges = new Set<string>()
    const edgeMap = new Map<string, GraphEdge>()
    for (const e of filteredEdges) {
      const src = typeof e.source === "string" ? e.source : e.source.id
      const tgt = typeof e.target === "string" ? e.target : e.target.id
      edgeMap.set(`${src}--${tgt}`, e)
      edgeMap.set(`${tgt}--${src}`, e)
    }

    const steps: { from: string; to: string; relType: string; category: string }[] = []
    const nodeMap = new Map(filteredNodes.map((n) => [n.id, n.name]))
    for (let i = 0; i < path.length - 1; i++) {
      pEdges.add(`${path[i]}--${path[i + 1]}`)
      pEdges.add(`${path[i + 1]}--${path[i]}`)
      const edge = edgeMap.get(`${path[i]}--${path[i + 1]}`)
      steps.push({
        from: nodeMap.get(path[i]) ?? path[i],
        to: nodeMap.get(path[i + 1]) ?? path[i + 1],
        relType: edge?.relation_type ?? "?",
        category: edge?.category ?? "other",
      })
    }

    const names = path.map((id) => nodeMap.get(id) ?? id)

    setPathNodes(pNodes)
    setPathEdges(pEdges)
    setPathInfo(names)
    setPathSteps(steps)
  }, [filteredNodeIds, filteredEdges, filteredNodes])

  const handleSearchPath = useCallback(() => {
    const a = pathSearchA.trim()
    const b = pathSearchB.trim()
    if (!a || !b) return
    const nodeA = filteredNodes.find((n) => n.name === a)
    const nodeB = filteredNodes.find((n) => n.name === b)
    if (!nodeA || !nodeB) return
    findPath(nodeA.id, nodeB.id)
  }, [pathSearchA, pathSearchB, filteredNodes, findPath])

  const clearPath = useCallback(() => {
    setPathStart(null)
    setPathNodes(new Set())
    setPathEdges(new Set())
    setPathInfo([])
  }, [])

  // 筛选变化时清理路径状态，避免幽灵高亮指向被过滤掉的节点
  useEffect(() => {
    clearPath()
  }, [debouncedMinChapters, debouncedMinEdgeWeight, hiddenCategories, clearPath])

  // Sort nodes by chapter_count desc so high-importance nodes claim label space first
  const graphData = useMemo(
    () => ({
      nodes: [...filteredNodes].sort((a, b) => b.chapter_count - a.chapter_count),
      links: filteredEdges,
    }),
    [filteredNodes, filteredEdges],
  )

  // Customize D3 forces — scale spacing with graph density
  useEffect(() => {
    const fg = graphRef.current
    if (!fg || filteredNodes.length === 0) return

    const nodeCount = filteredNodes.length

    // Charge: stronger repulsion for dense graphs
    const charge = fg.d3Force("charge")
    if (charge && typeof charge.strength === "function") {
      const baseCharge = nodeCount > 150 ? -60 : nodeCount > 80 ? -35 : -15
      charge.strength((node: GraphNode) => {
        const deg = degreeMap.get(node.id) || 0
        return deg <= 1 ? baseCharge * 0.6 : baseCharge - deg * 3
      })
    }

    // Link distance: spread connected nodes further in dense graphs
    const linkForce = fg.d3Force("link")
    if (linkForce && typeof linkForce.distance === "function") {
      const baseDist = nodeCount > 150 ? 70 : nodeCount > 80 ? 50 : 35
      linkForce.distance(baseDist)
    }

    const containRadius = Math.max(200, Math.sqrt(nodeCount) * 45)
    const containStrength = 0.06
    interface SimNode { x?: number; y?: number; vx?: number; vy?: number }
    let simNodes: SimNode[] = []
    const containment = Object.assign(
      (alpha: number) => {
        for (const node of simNodes) {
          const x = node.x || 0
          const y = node.y || 0
          const dist = Math.sqrt(x * x + y * y)
          if (dist > containRadius) {
            const k = ((dist - containRadius) / dist) * containStrength * alpha
            node.vx = (node.vx || 0) - x * k
            node.vy = (node.vy || 0) - y * k
          }
        }
      },
      { initialize: (nodes: SimNode[]) => { simNodes = nodes } },
    )
    fg.d3Force("containment", containment as never)

    fg.d3ReheatSimulation()
  }, [graphData, degreeMap, filteredNodes.length])

  const handleEngineStop = useCallback(() => {
    graphRef.current?.zoomToFit(400, 60)
  }, [])

  const handleNodeClick = useCallback(
    (node: GraphNode, event: MouseEvent) => {
      if (event.shiftKey) {
        if (!pathStart) {
          setPathStart(node.id)
          setPathNodes(new Set([node.id]))
          setPathEdges(new Set())
          setPathInfo([node.name])
        } else {
          findPath(pathStart, node.id)
          setPathStart(null)
        }
        return
      }
      clearPath()
      openEntityCard(node.name, "person")
    },
    [openEntityCard, pathStart, findPath, clearPath],
  )

  const hasPath = pathNodes.size > 1

  return (
    <VisualizationLayout>
      <div className="flex h-full flex-col">
        {/* 页头：eyebrow + 衬线标题 + 统计（warm-editorial） */}
        <div className="shrink-0 border-b border-stone-100 px-5 py-3.5 flex items-end justify-between gap-3">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
              可视化 · 关系图
            </div>
            <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">关系图</h1>
          </div>
          <span className="text-[11px] text-stone-500">
            <b className="font-display text-sm text-stone-900">{filteredNodes.length}</b> / {nodes.length} 人物
            <span className="mx-1.5 text-stone-300">·</span>
            <b className="font-display text-sm text-stone-900">{filteredEdges.length}</b> / {edges.length} 关系
          </span>
        </div>

        <div className="relative flex-1 min-h-0" ref={containerRef}>
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--c-surface)]/70">
            <p className="text-stone-400">正在加载关系图…</p>
          </div>
        )}

        {/* 空状态 / 错误态 */}
        {error ? (
          <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2.5 text-red-500">
            <p className="text-xs">{error}</p>
          </div>
        ) : !loading && nodes.length === 0 ? (
          <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2.5 text-stone-400">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
              <NetworkIcon className="text-stone-300" />
            </div>
            <p className="text-xs">完成章节分析后，人物关系会在这里自动连成网络</p>
          </div>
        ) : null}

        {/* Top-left controls */}
        <div className="absolute top-3 left-3 z-10 flex gap-1 flex-wrap items-start">
          <button
            onClick={() => { setShowFilters(!showFilters); setShowPathPanel(false) }}
            className={cn(
              "rounded-lg border px-2.5 py-1.5 text-xs font-medium transition",
              showFilters
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-stone-200 bg-[var(--c-surface)]/95 text-stone-600 hover:bg-stone-50",
            )}
          >
            筛选
          </button>
          <button
            onClick={() => { setShowPathPanel(!showPathPanel); setShowFilters(false) }}
            className={cn(
              "rounded-lg border px-2.5 py-1.5 text-xs font-medium transition",
              showPathPanel
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-stone-200 bg-[var(--c-surface)]/95 text-stone-600 hover:bg-stone-50",
            )}
          >
            路径查找
          </button>

          {/* Category filter chips */}
          <div className="w-px h-6 bg-stone-200 mx-0.5" />
          {ALL_CATEGORIES.map((cat) => {
            const count = categoryCounts[cat] ?? 0
            if (count === 0) return null
            const hidden = hiddenCategories.has(cat)
            return (
              <button
                key={cat}
                onClick={() => toggleCategory(cat)}
                className={cn(
                  "rounded-full px-2.5 py-1.5 text-[11px] font-medium transition",
                  hidden && "opacity-40",
                )}
                style={
                  hidden
                    ? { backgroundColor: "var(--c-surface)", border: "1px solid var(--c-border)", color: "var(--c-text-soft)" }
                    : { backgroundColor: CATEGORY_COLORS[cat], color: "#fff" }
                }
              >
                {CATEGORY_LABELS[cat]} {count}
              </button>
            )
          })}

          {showFilters && (
            <div className="absolute top-9 left-0 w-60 rounded-xl border border-stone-200 bg-[var(--c-surface)] p-3.5 shadow-lg space-y-3">
              <div>
                <label className="text-stone-500 text-xs">
                  最少出场章节: <span className="font-display font-bold text-stone-800">{minChapters}</span>
                </label>
                <input
                  type="range"
                  min={1}
                  max={Math.max(10, Math.round(nodes.length > 0 ? nodes[0].chapter_count / 2 : 10))}
                  value={minChapters}
                  onChange={(e) => setMinChapters(Number(e.target.value))}
                  className="w-full h-1.5 mt-1 accent-emerald-500"
                />
              </div>
              <div>
                <label className="text-stone-500 text-xs">
                  最少关系强度: <span className="font-display font-bold text-stone-800">{minEdgeWeight}</span>
                </label>
                <input
                  type="range"
                  min={1}
                  max={Math.max(5, maxEdgeWeight)}
                  value={minEdgeWeight}
                  onChange={(e) => setMinEdgeWeight(Number(e.target.value))}
                  className="w-full h-1.5 mt-1 accent-emerald-500"
                />
              </div>
              <p className="text-stone-400 text-[10px] border-t border-stone-100 pt-2">
                {filteredNodes.length}/{nodes.length} 人物，{filteredEdges.length}/{edges.length} 关系
                {hiddenCategories.size > 0 && (
                  <span className="ml-1 text-amber-600">
                    ({hiddenCategories.size} 类隐藏)
                  </span>
                )}
              </p>
            </div>
          )}

          {showPathPanel && (
            <div className="absolute top-9 left-0 w-64 rounded-xl border border-stone-200 bg-[var(--c-surface)] p-3.5 shadow-lg space-y-2">
              <p className="text-xs text-stone-500">
                Shift+点击两个人物节点，或输入名字搜索
              </p>
              <Input
                placeholder="人物 A"
                value={pathSearchA}
                onChange={(e) => setPathSearchA(e.target.value)}
                className="h-7 text-xs rounded-lg border-stone-200 focus:ring-2 focus:ring-emerald-200"
              />
              <Input
                placeholder="人物 B"
                value={pathSearchB}
                onChange={(e) => setPathSearchB(e.target.value)}
                className="h-7 text-xs rounded-lg border-stone-200 focus:ring-2 focus:ring-emerald-200"
              />
              <div className="flex gap-1.5">
                <button onClick={handleSearchPath} className="rounded-lg bg-emerald-500 px-3 py-1 text-xs font-medium text-white transition hover:bg-emerald-600">
                  查找
                </button>
                <button onClick={clearPath} className="rounded-lg border border-stone-200 px-3 py-1 text-xs text-stone-500 transition hover:bg-stone-50">
                  清除
                </button>
              </div>
              {pathInfo.length > 1 && (
                <div className="border-t border-stone-100 pt-2">
                  <p className="text-[10px] text-stone-400 mb-1">
                    最短路径 ({pathInfo.length - 1} 步)
                  </p>
                  <div className="text-xs space-y-0.5">
                    {pathSteps.map((step, i) => (
                      <span key={i}>
                        {i === 0 && <span className="font-medium">{step.from}</span>}
                        <span style={{ color: categoryColor(step.category) }}> →{step.relType}→ </span>
                        <span className="font-medium">{step.to}</span>
                        {i < pathSteps.length - 1 && " "}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {pathInfo.length === 0 && pathStart && (
                <p className="text-[10px] text-amber-600">
                  已选择起点，请 Shift+点击终点
                </p>
              )}
            </div>
          )}
        </div>

        {/* Path indicator bar */}
        {(hasPath || pathStart) && (
          <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-10 rounded-full border border-stone-200 bg-[var(--c-surface)]/95 px-4 py-1.5 shadow-lg flex items-center gap-2">
            {hasPath ? (
              <>
                <span className="text-xs flex items-center gap-0.5 flex-wrap">
                  {pathSteps.length > 0 ? pathSteps.map((step, i) => (
                    <span key={i} className="flex items-center gap-0.5">
                      {i === 0 && <span>{step.from}</span>}
                      <span style={{ color: categoryColor(step.category) }}>→<span className="text-[9px] mx-0.5">{step.relType}</span>→</span>
                      <span>{step.to}</span>
                    </span>
                  )) : <span>{pathInfo.join(" → ")}</span>}
                </span>
                <button onClick={clearPath} className="rounded-md px-2 py-0.5 text-[11px] text-stone-500 transition hover:bg-stone-100">
                  清除
                </button>
              </>
            ) : (
              <span className="text-xs text-amber-600">
                Shift+点击第二个人物查找路径
              </span>
            )}
          </div>
        )}

        {/* Legend */}
        <div className="absolute top-3 right-3 z-10 flex flex-col gap-2">
          <div className="rounded-xl border border-stone-200 bg-[var(--c-surface)]/95 p-2.5">
            <p className="text-stone-400 mb-1.5 text-[10px] font-semibold uppercase tracking-wider">关系线</p>
            {ALL_CATEGORIES.map((cat) => {
              const count = categoryCounts[cat] ?? 0
              if (count === 0) return null
              const hidden = hiddenCategories.has(cat)
              return (
                <div
                  key={cat}
                  className={cn(
                    "flex items-center gap-1.5 text-xs cursor-pointer rounded-md px-1 py-0.5 hover:bg-emerald-50/40 transition-colors",
                    hidden && "opacity-40",
                  )}
                  onClick={() => toggleCategory(cat)}
                >
                  <span
                    className="inline-block h-0.5 w-4 rounded-full"
                    style={{ backgroundColor: CATEGORY_COLORS[cat] }}
                  />
                  <span className="text-stone-600">{CATEGORY_LABELS[cat]}</span>
                  <span className="text-stone-400 text-[10px]">{count}</span>
                </div>
              )
            })}
          </div>

          {orgColorMap.size > 0 && (
            <div className="rounded-xl border border-stone-200 bg-[var(--c-surface)]/95 p-2.5">
              <p className="text-stone-400 mb-1.5 text-[10px] font-semibold uppercase tracking-wider">组织</p>
              {Array.from(orgColorMap.entries()).map(([org, color]) => (
                <div key={org} className="flex items-center gap-1.5 text-xs text-stone-600">
                  <span
                    className="inline-block size-2.5 rounded-full"
                    style={{ backgroundColor: color }}
                  />
                  {org}
                </div>
              ))}
            </div>
          )}
        </div>

        <ForceGraph2D
          ref={graphRef}
          graphData={graphData}
          width={dimensions.width}
          height={dimensions.height}
          nodeLabel={(node: GraphNode) => {
            const aliasStr = node.aliases?.length ? ` (${node.aliases.join("/")})` : ""
            return `${node.name}${aliasStr} — ${node.chapter_count}章${node.org ? ` · ${node.org}` : ""}`
          }}
          nodeVal={(node: GraphNode) => Math.max(2, Math.sqrt(node.chapter_count) * 2)}
          nodeColor={(node: GraphNode) => {
            if (hasPath) {
              if (pathNodes.has(node.id)) return "#f59e0b"
              return "#e5e7eb"
            }
            if (pathStart === node.id) return "#f59e0b"
            if (hoverNode && !connectedNodes.has(node.id)) return "#d1d5db"
            return node.org ? (orgColorMap.get(node.org) ?? "#6b7280") : "#6b7280"
          }}
          nodeCanvasObject={(node: GraphNode, ctx, globalScale) => {
            // Reset collision rects at start of each frame
            const now = performance.now()
            if (now - lastFrameRef.current > 8) {
              labelRectsRef.current = []
              lastFrameRef.current = now
            }

            const isOnPath = hasPath && pathNodes.has(node.id)
            const isPathStart = pathStart === node.id
            const isHovered = hoverNode === node.id
            const isConnected = hoverNode != null && connectedNodes.has(node.id)
            const size = isOnPath
              ? Math.max(5, Math.sqrt(node.chapter_count) * 2)
              : Math.max(3, Math.sqrt(node.chapter_count) * 1.5)

            const color = isOnPath || isPathStart
              ? "#f59e0b"
              : hasPath
                ? "#e5e7eb"
                : hoverNode && !connectedNodes.has(node.id)
                  ? "#d1d5db"
                  : node.org
                    ? (orgColorMap.get(node.org) ?? "#6b7280")
                    : "#6b7280"

            // Draw circle
            ctx.beginPath()
            ctx.arc(node.x!, node.y!, size, 0, 2 * Math.PI)
            ctx.fillStyle = color
            ctx.fill()

            // Path node ring
            if (isOnPath || isPathStart) {
              ctx.beginPath()
              ctx.arc(node.x!, node.y!, size + 2, 0, 2 * Math.PI)
              ctx.strokeStyle = "#d97706"
              ctx.lineWidth = 1.5
              ctx.stroke()
            }

            // User-edited node ring (manual alias merge/split) — violet, dashed
            if (node.edit_status === "edited") {
              ctx.beginPath()
              ctx.arc(node.x!, node.y!, size + 3.5, 0, 2 * Math.PI)
              ctx.strokeStyle = "#7c3aed"
              ctx.lineWidth = 1.2
              ctx.setLineDash([3, 2])
              ctx.stroke()
              ctx.setLineDash([])
            }

            // ── Label rendering (improved readability) ──
            const alwaysShow = isOnPath || isPathStart || isHovered || isConnected
            const chapterThreshold = Math.max(2, Math.round(20 / globalScale))
            const showLabel = alwaysShow || node.chapter_count >= chapterThreshold

            if (showLabel) {
              const dark = isDarkRef.current
              const fontSize = 13 / globalScale
              const isBold = isOnPath || isHovered
              ctx.font = isBold
                ? `bold ${fontSize}px system-ui, sans-serif`
                : `${fontSize}px system-ui, sans-serif`
              const labelW = ctx.measureText(node.name).width
              const labelH = fontSize * 1.3
              const labelPad = 4 / globalScale

              // Check if label fits inside the circle (large nodes at current zoom)
              const isDimmed = (hasPath && !isOnPath && !isPathStart) ||
                               (hoverNode !== null && !connectedNodes.has(node.id))
              const fitsInside = !isDimmed && (labelW + labelPad) < size * 2 && labelH < size * 1.6

              if (fitsInside) {
                // Register circle footprint for collision protection
                labelRectsRef.current.push({
                  x: node.x! - size, y: node.y! - size,
                  w: size * 2, h: size * 2,
                })
                // Render label centered inside the circle
                ctx.font = `600 ${fontSize}px system-ui, sans-serif`
                ctx.textAlign = "center"
                ctx.textBaseline = "middle"
                // Dark outline for legibility on any color background
                ctx.strokeStyle = "rgba(0,0,0,0.35)"
                ctx.lineWidth = 2.5 / globalScale
                ctx.lineJoin = "round"
                ctx.strokeText(node.name, node.x!, node.y!)
                ctx.fillStyle = "#ffffff"
                ctx.fillText(node.name, node.x!, node.y!)
              } else {
                // Below-node label with background pill
                const labelX = node.x! - labelW / 2
                const labelY = node.y! + size + 2 / globalScale

                // Collision detection
                const rect = { x: labelX, y: labelY, w: labelW, h: labelH }
                let overlaps = false
                if (!alwaysShow) {
                  for (const p of labelRectsRef.current) {
                    if (
                      rect.x < p.x + p.w && rect.x + rect.w > p.x &&
                      rect.y < p.y + p.h && rect.y + rect.h > p.y
                    ) {
                      overlaps = true
                      break
                    }
                  }
                }

                if (!overlaps) {
                  labelRectsRef.current.push(rect)

                  // Background pill — theme-aware
                  const padX = 2 / globalScale
                  const padY = 1 / globalScale
                  ctx.fillStyle = dark ? "rgba(30,30,30,0.85)" : "rgba(255,255,255,0.85)"
                  ctx.beginPath()
                  const rx = labelX - padX
                  const ry = labelY - padY
                  const rw = labelW + padX * 2
                  const rh = labelH + padY * 2
                  const cr = 2 / globalScale
                  ctx.moveTo(rx + cr, ry)
                  ctx.lineTo(rx + rw - cr, ry)
                  ctx.quadraticCurveTo(rx + rw, ry, rx + rw, ry + cr)
                  ctx.lineTo(rx + rw, ry + rh - cr)
                  ctx.quadraticCurveTo(rx + rw, ry + rh, rx + rw - cr, ry + rh)
                  ctx.lineTo(rx + cr, ry + rh)
                  ctx.quadraticCurveTo(rx, ry + rh, rx, ry + rh - cr)
                  ctx.lineTo(rx, ry + cr)
                  ctx.quadraticCurveTo(rx, ry, rx + cr, ry)
                  ctx.fill()

                  // Text color: theme-aware high contrast
                  ctx.textAlign = "center"
                  ctx.textBaseline = "top"
                  ctx.fillStyle = isOnPath || isPathStart
                    ? "#92400e"
                    : hasPath
                      ? "#9ca3af"
                      : hoverNode && !connectedNodes.has(node.id)
                        ? "#9ca3af"
                        : dark ? "#e5e7eb" : "#111827"
                  ctx.fillText(node.name, node.x!, labelY)
                }
              }
            }
          }}
          linkColor={(edge: GraphEdge) => {
            const ek = edgeKey(edge)
            if (hasPath) {
              if (pathEdges.has(ek)) return categoryColor(edge.category ?? "other")
              return isDarkRef.current ? "#374151" : "#f3f4f6"
            }
            if (hoverNode) {
              const src = typeof edge.source === "string" ? edge.source : edge.source.id
              const tgt = typeof edge.target === "string" ? edge.target : edge.target.id
              if (!connectedNodes.has(src) || !connectedNodes.has(tgt)) {
                return isDarkRef.current ? "#374151" : "#e5e7eb"
              }
            }
            return categoryColor(edge.category ?? "other")
          }}
          linkWidth={(edge: GraphEdge) => {
            if (hasPath && pathEdges.has(edgeKey(edge))) return 3
            return Math.max(0.5, Math.min(edge.weight * 0.8, 5))
          }}
          linkLineDash={(edge: GraphEdge) => {
            // Dashed lines for weak edges
            if (edge.weight <= 1) return [2, 2]
            return []
          }}
          linkLabel={(edge: GraphEdge) => {
            const types = edge.all_types ?? [edge.relation_type]
            const cat = edge.category ? ` [${CATEGORY_LABELS[edge.category] ?? edge.category}]` : ""
            if (types.length > 1) {
              return `${types.join("/")} (${edge.weight}章)${cat}`
            }
            return `${edge.relation_type} (${edge.weight}章)${cat}`
          }}
          linkDirectionalParticles={0}
          onNodeClick={handleNodeClick}
          onNodeHover={(node: GraphNode | null) => setHoverNode(node?.id ?? null)}
          cooldownTicks={100}
          d3AlphaDecay={0.02}
          d3VelocityDecay={0.3}
          onEngineStop={handleEngineStop}
        />

        {novelId && <EntityCardDrawer novelId={novelId} />}
        </div>
      </div>
    </VisualizationLayout>
  )
}

/** 网络图标（空状态用，内联避免额外 import） */
function NetworkIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <circle cx="12" cy="5" r="2.5" />
      <circle cx="5" cy="18" r="2.5" />
      <circle cx="19" cy="18" r="2.5" />
      <path d="M12 7.5v4M10.4 15.5 7 16.7M13.6 15.5l3.4 1.2M5 15.5h14" />
    </svg>
  )
}
