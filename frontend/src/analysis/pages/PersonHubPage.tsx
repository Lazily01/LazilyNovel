import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { useParams } from "react-router-dom"
import ForceGraph2D, { type ForceGraphMethods, type LinkObject, type NodeObject } from "react-force-graph-2d"
import {
  Loader2,
  Network,
  X,
} from "lucide-react"
import { fetchEntityProfile, fetchGraphData, fetchNovel, fetchPersons, type PersonSummary } from "../api/client"
import type { PersonProfile } from "../api/types"
import EntityModal from "../components/person/EntityModal"
import { PersonChapterWorkspace } from "../components/person/PersonChapterWorkspace"
import { goPath } from "../lib/mainBridge"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useVisualizationFocusStore } from "../stores/visualizationFocusStore"
import {
  ALL_CATEGORIES,
  categoryColor,
  CATEGORY_LABELS,
  type GraphEdge,
  type GraphNode,
} from "../lib/graphTypes"

/**
 * 人物页以角色卡为主视图；完整关系图保留为“关键关系”里的弹窗入口。
 */

export default function PersonHubPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const {
    chapterStart, chapterEnd,
    setRange, setAnalyzedRange, resetForNovel,
  } = useChapterRangeStore()
  const focusPerson = useVisualizationFocusStore((s) => s.focusPerson)
  const setFocusPerson = useVisualizationFocusStore((s) => s.setFocusPerson)

  const [persons, setPersons] = useState<PersonSummary[]>([])
  const [nodes, setNodes] = useState<GraphNode[]>([])
  const [edges, setEdges] = useState<GraphEdge[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  const [graphRefreshing, setGraphRefreshing] = useState(false)
  const [hiddenCategories, setHiddenCategories] = useState<Set<string>>(new Set())
  const [selected, setSelected] = useState<string | null>(null)
  const [profile, setProfile] = useState<PersonProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [timelineTarget, setTimelineTarget] = useState<string | null>(null)
  const [novelTitle, setNovelTitle] = useState("")
  const [graphDialogOpen, setGraphDialogOpen] = useState(false)

  const graphRef = useRef<ForceGraphMethods<NodeObject<GraphNode>, LinkObject<GraphNode, GraphEdge>> | undefined>(undefined)
  const graphBoxRef = useRef<HTMLDivElement | null>(null)
  const [dimensions, setDimensions] = useState({ width: 0, height: 0 })

  useEffect(() => {
    if (!graphDialogOpen) return
    const el = graphBoxRef.current
    if (!el) return
    const obs = new ResizeObserver(([entry]) => {
      setDimensions({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    obs.observe(el)
    return () => obs.disconnect()
  }, [graphDialogOpen])
  const lastRangeRef = useRef<{ s: number; e: number } | null>(null)
  const didInitRef = useRef(false)

  // ── 名册：按书取一次（左栏保持稳定，不随章节范围重建） ──
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    fetchNovel(novelId)
      .then((novel) => { if (!cancelled) setNovelTitle(novel.title) })
      .catch(() => { if (!cancelled) setNovelTitle("") })
    fetchPersons(novelId)
      .then((res) => { if (!cancelled) setPersons(res.persons) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [novelId])

  useEffect(() => {
    if (selected || persons.length === 0) return
    setSelected(persons[0].name)
  }, [persons, selected])

  useEffect(() => { resetForNovel(novelId ?? "") }, [novelId, resetForNovel])

  // ── 关系图：按 [书, 章节] 取，换范围软刷新 ──
  useEffect(() => {
    if (!novelId) return
    const hasExplicit = !(chapterStart <= 1 && chapterEnd <= 1)
    if (hasExplicit && lastRangeRef.current
      && lastRangeRef.current.s === chapterStart && lastRangeRef.current.e === chapterEnd) {
      return
    }
    let cancelled = false
    if (didInitRef.current) setGraphRefreshing(true)
    const req = hasExplicit
      ? fetchGraphData(novelId, chapterStart, chapterEnd)
      : fetchGraphData(novelId)
    req.then((data) => {
      if (cancelled) return
      setNodes((data.nodes ?? []) as GraphNode[])
      setEdges((data.edges ?? []) as GraphEdge[])
      if (data.analyzed_range && (data.analyzed_range as number[])[0] > 0) {
        const [first, last] = data.analyzed_range as number[]
        setAnalyzedRange(first, last)
        lastRangeRef.current = hasExplicit ? { s: chapterStart, e: chapterEnd } : { s: first, e: last }
      }
      setInitialLoading(false)
      setGraphRefreshing(false)
      didInitRef.current = true
    }).catch(() => {
      if (cancelled) return
      setInitialError((prev) => prev ?? "关系图加载失败")
      setInitialLoading(false)
      setGraphRefreshing(false)
    })
    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd, setAnalyzedRange])

  // ── 档案：选中即取 ──
  useEffect(() => {
    if (!novelId || !selected) { setProfile(null); return }
    let cancelled = false
    setProfileLoading(true)
    fetchEntityProfile(novelId, selected, "person")
      .then((res) => {
        if (cancelled) return
        setProfile(res && (res as unknown as PersonProfile).type === "person" ? (res as unknown as PersonProfile) : null)
      })
      .catch(() => { if (!cancelled) setProfile(null) })
      .finally(() => { if (!cancelled) setProfileLoading(false) })
    return () => { cancelled = true }
  }, [novelId, selected])

  // 外部定位（如从档案弹窗「关系图定位此人」跳来）：选中并清除
  useEffect(() => {
    if (!focusPerson) return
    setSelected(focusPerson)
    setFocusPerson(null)
  }, [focusPerson, setFocusPerson])

  // ── 选中的邻居集合：图聚焦淡化用 ──
  const neighborIds = useMemo(() => {
    if (!selected) return null
    const s = new Set<string>([selected])
    for (const e of edges) {
      const a = typeof e.source === "string" ? e.source : e.source.id
      const b = typeof e.target === "string" ? e.target : e.target.id
      if (a === selected) s.add(b)
      if (b === selected) s.add(a)
    }
    return s
  }, [edges, selected])

  const visibleEdges = useMemo(
    () => edges.filter((e) => !e.category || !hiddenCategories.has(e.category)),
    [edges, hiddenCategories],
  )

  const filteredNodes = useMemo(() => {
    // 只有用户主动隐藏了某类关系时才收敛节点。默认必须显示全部人物 ——
    // 否则「没有任何关系边」的孤点会凭空从图上消失（名册里还看得见，图上却没有）。
    // 注：这里原先是 visibleEdges.size（数组上没有 size，恒为 undefined），
    // 于是这段收敛逻辑从来没生效过；改成按隐藏类别判定，语义才对得上。
    const keep = hiddenCategories.size > 0 ? new Set<string>() : null
    if (keep) {
      for (const e of visibleEdges) {
        keep.add(typeof e.source === "string" ? e.source : e.source.id)
        keep.add(typeof e.target === "string" ? e.target : e.target.id)
      }
    }
    return keep ? nodes.filter((node) => keep.has(node.id)) : nodes
  }, [nodes, visibleEdges, hiddenCategories])

  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])

  const selectedSummary = selected ? persons.find((p) => p.name === selected) ?? null : null

  const selectPerson = useCallback((name: string) => {
    setSelected(name)
  }, [])

  useEffect(() => {
    if (!graphDialogOpen) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = "hidden"
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setGraphDialogOpen(false)
    }
    window.addEventListener("keydown", handleKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener("keydown", handleKeyDown)
    }
  }, [graphDialogOpen])

  /** 图引擎稳定后缩放到全貌 */
  const handleEngineStop = useCallback(() => {
    if (dimensions.width > 0) graphRef.current?.zoomToFit(400, 70)
  }, [dimensions.width])

  useEffect(() => {
    if (!graphDialogOpen || dimensions.width === 0) return
    const timer = window.setTimeout(() => graphRef.current?.zoomToFit(350, 70), 450)
    return () => window.clearTimeout(timer)
  }, [graphDialogOpen, dimensions.width, filteredNodes.length])

  // ── 力模型调参（自原 GraphPage 迁移）：按节点密度调斥力/链距，散开防扎堆 ──
  const degreeMap = useMemo(() => {
    const m = new Map<string, number>()
    for (const e of edges) {
      const a = typeof e.source === "string" ? e.source : e.source.id
      const b = typeof e.target === "string" ? e.target : e.target.id
      m.set(a, (m.get(a) ?? 0) + 1)
      m.set(b, (m.get(b) ?? 0) + 1)
    }
    return m
  }, [edges])

  useEffect(() => {
    const fg = graphRef.current
    if (!fg || filteredNodes.length === 0 || dimensions.width === 0) return
    const nodeCount = filteredNodes.length

    const charge = fg.d3Force("charge")
    if (charge && typeof charge.strength === "function") {
      const base = nodeCount > 150 ? -120 : nodeCount > 80 ? -90 : -200
      charge.strength((node: GraphNode) => {
        const deg = degreeMap.get(node.id) ?? 0
        return deg <= 1 ? base * 0.6 : base - deg * 6
      })
    }
    const linkForce = fg.d3Force("link")
    if (linkForce && typeof linkForce.distance === "function") {
      linkForce.distance(nodeCount > 150 ? 90 : nodeCount > 80 ? 70 : 85)
    }
    const containRadius = Math.max(200, Math.sqrt(nodeCount) * 45)
    interface SimNode { x?: number; y?: number; vx?: number; vy?: number }
    let simNodes: SimNode[] = []
    const containment = Object.assign(
      (alpha: number) => {
        for (const node of simNodes) {
          const x = node.x || 0
          const y = node.y || 0
          const dist = Math.sqrt(x * x + y * y)
          if (dist > containRadius) {
            const k = ((dist - containRadius) / dist) * 0.06 * alpha
            node.vx = (node.vx || 0) - x * k
            node.vy = (node.vy || 0) - y * k
          }
        }
      },
      { initialize: (nodes: SimNode[]) => { simNodes = nodes } },
    )
    fg.d3Force("containment", containment as never)
    // 调参后重跑模拟，让新力模型生效（engineStop 后会再次触发 zoomToFit）
    if (typeof fg.d3ReheatSimulation === "function") fg.d3ReheatSimulation()
  }, [filteredNodes, edges, dimensions.width, degreeMap])

  // ── 画布绘制：节点 + CJK 标签 + 选中环 + 淡化 ──
  const paintNode = useCallback((node: GraphNode, ctx: CanvasRenderingContext2D, globalScale: number) => {
    const dim = neighborIds ? !neighborIds.has(node.id) : false
    const isSel = node.id === selected
    const r = 4 + Math.sqrt(node.chapter_count) * 1.7
    const { x, y } = node
    if (x == null || y == null) return

    ctx.globalAlpha = dim ? 0.16 : 1

    if (isSel) {
      ctx.beginPath()
      ctx.setLineDash([3, 3])
      ctx.strokeStyle = "#8a5a32"
      ctx.lineWidth = 1.2 / globalScale
      ctx.arc(x, y, r + 5 / globalScale, 0, 2 * Math.PI)
      ctx.stroke()
      ctx.setLineDash([])
    }

    ctx.beginPath()
    ctx.arc(x, y, r, 0, 2 * Math.PI)
    ctx.fillStyle = isSel ? "#5a3a1e" : "#fdfcf7"
    ctx.fill()
    ctx.strokeStyle = dim ? "#c9bfa8" : isSel ? "#5a3a1e" : "#6b6557"
    ctx.lineWidth = 1.1 / globalScale
    ctx.stroke()

    const fontSize = Math.max(11 / globalScale, 3)
    ctx.font = `${isSel ? 600 : 400} ${fontSize}px PingFang SC, sans-serif`
    ctx.textAlign = "center"
    ctx.textBaseline = "top"
    ctx.fillStyle = isSel ? "#5a3a1e" : "#3d382e"
    ctx.fillText(node.name, x, y + r + 2 / globalScale)

    ctx.globalAlpha = 1
  }, [neighborIds, selected])


  const paintLinkColor = useCallback((edge: GraphEdge) => {
    const a = typeof edge.source === "string" ? edge.source : edge.source.id
    const b = typeof edge.target === "string" ? edge.target : edge.target.id
    const adjacent = selected ? a === selected || b === selected : true
    if (neighborIds && !adjacent) return "rgba(160,150,130,0.10)"
    return categoryColor(edge.category ?? "other")
  }, [neighborIds, selected])
  const paintLinkWidth = useCallback((edge: GraphEdge) => {
    const a = typeof edge.source === "string" ? edge.source : edge.source.id
    const b = typeof edge.target === "string" ? edge.target : edge.target.id
    return selected && (a === selected || b === selected) ? 2 : 1
  }, [selected])
  /** 自绘连线 + 中点关系类型文字：选中人物的相邻边恒显示，无选中时放大到一定程度才显示 */
  const paintLink = useCallback((edge: GraphEdge, ctx: CanvasRenderingContext2D, globalScale: number) => {
    const a = typeof edge.source === "string" ? edge.source : edge.source.id
    const b = typeof edge.target === "string" ? edge.target : edge.target.id
    const na = nodeById.get(a)
    const nb = nodeById.get(b)
    if (!na || !nb || na.x == null || nb.y == null || nb.x == null || na.y == null) return
    const adjacent = selected ? a === selected || b === selected : true
    const dim = neighborIds ? !adjacent : false
    const color = paintLinkColor(edge)

    ctx.globalAlpha = dim ? 0.08 : 0.85
    ctx.beginPath()
    ctx.moveTo(na.x, na.y)
    ctx.lineTo(nb.x, nb.y)
    ctx.strokeStyle = color
    ctx.lineWidth = paintLinkWidth(edge)
    ctx.stroke()

    const showLabel = selected ? adjacent : globalScale >= 1.4
    if (showLabel && !dim) {
      const text = edge.relation_type || CATEGORY_LABELS[edge.category ?? "other"] || ""
      const mx = (na.x + nb.x) / 2
      const my = (na.y + nb.y) / 2
      const fontSize = 10 / globalScale
      ctx.font = `${fontSize}px PingFang SC, sans-serif`
      ctx.textAlign = "center"
      ctx.textBaseline = "middle"
      const w = ctx.measureText(text).width
      ctx.fillStyle = "rgba(253,252,247,0.88)"
      ctx.fillRect(mx - w / 2 - 2 / globalScale, my - fontSize / 2 - 1.5 / globalScale, w + 4 / globalScale, fontSize + 3 / globalScale)
      ctx.fillStyle = color
      ctx.fillText(text, mx, my)
    }
    ctx.globalAlpha = 1
  }, [neighborIds, selected, nodeById, paintLinkColor, paintLinkWidth])

  if (initialLoading) {
    return <div className="flex h-64 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }
  if (initialError) {
    return <div className="flex h-64 items-center justify-center text-sm text-stone-400">{initialError}</div>
  }

  const rangeLabel = `${chapterStart}–${chapterEnd} 章`

  return (
    <div className="h-[calc(100vh-130px)] min-h-[560px]">
      <PersonChapterWorkspace
        bookTitle={novelTitle || "当前作品"}
        chapterLabel={chapterStart === chapterEnd ? `第 ${chapterEnd} 章` : `第 ${chapterStart}–${chapterEnd} 章`}
        selected={selected}
        summary={selectedSummary}
        profile={profile}
        loading={profileLoading}
        persons={persons}
        chapterPersonNames={nodes.map((node) => node.id)}
        onSelectPerson={selectPerson}
        onOpenTimeline={() => selected && setTimelineTarget(selected)}
        onOpenGraph={() => setGraphDialogOpen(true)}
        onClose={() => goPath(`/story/${novelId}?chapter=${chapterEnd}`)}
      />

      {timelineTarget && novelId && (
        <EntityModal
          novelId={novelId}
          type="person"
          name={timelineTarget}
          initialTab="tl"
          onClose={() => setTimelineTarget(null)}
        />
      )}

      {graphDialogOpen && createPortal(
        <section
          className="pcw-graph-dialog"
          role="dialog"
          aria-modal="true"
          aria-label={`${selected ?? "人物"}的关系图谱`}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setGraphDialogOpen(false)
          }}
        >
          <div className="pcw-graph-modal">
            <header className="pcw-graph-head">
              <div className="pcw-graph-title">
                <span><Network size={14} />人物关系图谱</span>
                <h2>{selected ? `${selected} · 一度关系` : "全部人物关系"}</h2>
                <p>节点大小代表出场章数，点击人物回到对应角色卡。</p>
              </div>
              <div className="pcw-graph-range">
                <span>章节</span>
                <ChapterSelect value={chapterStart} onChange={(value) => setRange(value, Math.max(value, chapterEnd))} label="从" />
                <span>到</span>
                <ChapterSelect value={chapterEnd} onChange={(value) => setRange(Math.min(value, chapterStart), value)} />
              </div>
              <button
                className="pcw-graph-close"
                type="button"
                onClick={() => setGraphDialogOpen(false)}
                aria-label="关闭关系图谱"
              >
                <X size={18} />
              </button>
            </header>

            <div ref={graphBoxRef} className="pcw-graph-canvas">
              <ForceGraph2D
                ref={graphRef}
                graphData={{
                  nodes: [...filteredNodes].sort((a, b) => b.chapter_count - a.chapter_count),
                  links: visibleEdges,
                }}
                width={dimensions.width || undefined}
                height={dimensions.height || undefined}
                backgroundColor="rgba(0,0,0,0)"
                nodeRelSize={4}
                nodeVal={(node: GraphNode) => Math.max(2, Math.sqrt(node.chapter_count) * 2)}
                nodeCanvasObject={paintNode}
                nodeLabel={(node: GraphNode) => `${node.name} · ${node.chapter_count > 0 ? `${node.chapter_count} 章` : "设定人物"}`}
                linkCanvasObject={paintLink}
                linkColor={paintLinkColor}
                linkWidth={paintLinkWidth}
                linkLabel={(edge: GraphEdge) => {
                  const types = edge.all_types?.length ? edge.all_types.join(" / ") : edge.relation_type
                  return `${types} · ${edge.chapters?.length ? `${edge.chapters.length} 章` : "设定关系"}`
                }}
                onNodeClick={(node: GraphNode) => {
                  selectPerson(node.id)
                  setGraphDialogOpen(false)
                }}
                onEngineStop={handleEngineStop}
                cooldownTime={2500}
                enableNodeDrag
                minZoom={0.3}
                maxZoom={6}
              />

              <div className="pcw-graph-filters">
                {ALL_CATEGORIES.map((category) => {
                  const hidden = hiddenCategories.has(category)
                  return (
                    <button
                      key={category}
                      type="button"
                      onClick={() => setHiddenCategories((previous) => {
                        const next = new Set(previous)
                        if (next.has(category)) next.delete(category)
                        else next.add(category)
                        return next
                      })}
                      className={hidden ? "is-hidden" : ""}
                    >
                      <span style={{ background: hidden ? "var(--c-border)" : categoryColor(category) }} />
                      {CATEGORY_LABELS[category]}
                    </button>
                  )
                })}
              </div>

              {graphRefreshing && (
                <div className="pcw-graph-loading" role="status">
                  <Loader2 size={12} className="animate-spin" />
                  {rangeLabel}加载中…
                </div>
              )}

              <div className="pcw-graph-legend">
                <span>虚线圆 = 当前人物</span>
                <span>点击节点 → 返回对应角色卡</span>
              </div>
            </div>
          </div>
        </section>,
        document.body,
      )}
    </div>
  )

}
// ─── 章节范围下拉（与世界工作台同款） ───────────────────────────────────────
function ChapterSelect({ value, onChange, label }: {
  value: number
  onChange: (v: number) => void
  label?: string
}) {
  const max = useChapterRangeStore((s) => s.analyzedLast) || 1
  const options = Array.from({ length: max }, (_, i) => i + 1)
  return (
    <label className="flex items-center gap-1">
      {label && <span className="text-[11px] text-stone-400">{label}</span>}
      <select
        value={Math.min(value, max)}
        onChange={(e) => onChange(Number(e.target.value))}
        aria-label={`${label || "章节"}选择`}
        className="cursor-pointer rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-1.5 py-1 text-xs text-stone-800 outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
      >
        {options.map((n) => (
          <option key={n} value={n}>第 {n} 章</option>
        ))}
      </select>
    </label>
  )
}
