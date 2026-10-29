import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import ForceGraph2D, { type ForceGraphMethods, type LinkObject, type NodeObject } from "react-force-graph-2d"
import {
  ChevronRight,
  GitFork,
  Loader2,
  Network,
  Rows3,
  Search,
} from "lucide-react"
import { fetchEntityProfile, fetchGraphData, fetchPersons, type PersonSummary } from "../api/client"
import type { PersonProfile } from "../api/types"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useVisualizationFocusStore } from "../stores/visualizationFocusStore"
import {
  ALL_CATEGORIES,
  categoryColor,
  CATEGORY_LABELS,
  type GraphEdge,
  type GraphNode,
} from "../lib/graphTypes"
import { cn } from "../lib/utils"

/**
 * 人物工作台：名册 / 关系图 / 档案 三栏（2026-09-13 改版，替代原 PersonsPage + GraphPage）。
 *
 * 弹窗三规则（原 619 行 EntityModal 大弹窗就此拆散）：
 * ① 看档案 → 右栏就地切换，关系图始终可见；
 * ② 写操作（别名修正等）→ 小对话框，只装表单；
 * ③ 跨页深查阅（时间线）→ 跳整页。
 *
 * 右栏档案三段：你是谁（名字/别名/外貌·含演变）→ 你和谁（关系·按章节范围）→
 * 你做了什么（经历/物品，默认折叠）。
 */
type ViewMode = "graph" | "list"

const ROLE_LABELS: Record<PersonSummary["role"], string> = {
  main: "主角",
  major: "重要",
  minor: "配角",
}

function chapterSpanLabel(chapters: number[]): string {
  const textChapters = chapters.filter((chapter) => chapter > 0)
  if (textChapters.length === 0) return "设定关系"
  return `第 ${textChapters[0]}–${textChapters[textChapters.length - 1]} 章`
}

export default function PersonHubPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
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
  const [view, setView] = useState<ViewMode>("graph")
  const [search, setSearch] = useState("")
  const [roleFilter, setRoleFilter] = useState<PersonSummary["role"] | null>(null)
  const [hiddenCategories, setHiddenCategories] = useState<Set<string>>(new Set())
  const [selected, setSelected] = useState<string | null>(null)
  const [profile, setProfile] = useState<PersonProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [lookView, setLookView] = useState<"first" | "evo">("first")

  const graphRef = useRef<ForceGraphMethods<NodeObject<GraphNode>, LinkObject<GraphNode, GraphEdge>> | undefined>(undefined)
  const graphBoxRef = useRef<HTMLDivElement | null>(null)
  const [dimensions, setDimensions] = useState({ width: 0, height: 0 })

  useEffect(() => {
    const el = graphBoxRef.current
    if (!el) return
    const obs = new ResizeObserver(([entry]) => {
      setDimensions({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    obs.observe(el)
    return () => obs.disconnect()
  }, [initialLoading, view])
  const lastRangeRef = useRef<{ s: number; e: number } | null>(null)
  const didInitRef = useRef(false)

  // ── 名册：按书取一次（左栏保持稳定，不随章节范围重建） ──
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    fetchPersons(novelId)
      .then((res) => { if (!cancelled) setPersons(res.persons) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [novelId])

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
    setLookView("first")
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
    const q = search.trim().toLowerCase()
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
    return nodes.filter((n) => {
      if (keep && !keep.has(n.id)) return false
      if (q && !n.name.toLowerCase().includes(q)
        && !(n.aliases ?? []).some((a) => a.toLowerCase().includes(q))) return false
      return true
    })
  }, [nodes, visibleEdges, search, hiddenCategories])

  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])

  // ── 选中即镜头居中：平移到该人物，当前缩放不足时顺带放大 ──
  useEffect(() => {
    if (!selected || dimensions.width === 0) return
    const t = setTimeout(() => {
      const fg = graphRef.current
      const node = nodeById.get(selected)
      if (!fg || !node || node.x == null || node.y == null) return
      const zoomed = typeof fg.zoom === "function"
      fg.centerAt(node.x, node.y, 600)
      if (zoomed) {
        const k = fg.zoom()
        if (typeof k === "number" && k < 2) fg.zoom(2.2, 600)
      }
    }, 60)
    return () => clearTimeout(t)
  }, [selected, nodeById, dimensions.width])
  const selectedSummary = selected ? persons.find((p) => p.name === selected) ?? null : null

  /** 图引擎稳定后缩放到全貌 */
  const handleEngineStop = useCallback(() => {
    if (dimensions.width > 0) graphRef.current?.zoomToFit(400, 60)
  }, [dimensions.width])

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
  const rosterFiltered = persons.filter((p) => {
    if (roleFilter && p.role !== roleFilter) return false
    if (roleFilter && roleFilter !== "main" && p.chapter_count === 0) return false
    const q = search.trim().toLowerCase()
    if (q && !p.name.toLowerCase().includes(q)
      && !p.aliases.some((a) => a.toLowerCase().includes(q))) return false
    return true
  })

  const listRows = [...nodes]
    .sort((a, b) => b.chapter_count - a.chapter_count)
    .filter((n) => {
      const q = search.trim().toLowerCase()
      if (q && !n.name.toLowerCase().includes(q)) return false
      return true
    })

  return (
    <div className="flex h-[calc(100vh-130px)] min-h-[520px] flex-col gap-3 p-3">
      {/* 头部：视图切换 + 章节范围 + 搜索 */}
      <header className="flex shrink-0 flex-wrap items-center gap-3">
        <div className="wb-tabs" role="tablist" aria-label="工作台视图">
          <button role="tab" aria-selected={view === "graph"} className={cn("wb-tab", view === "graph" && "on")} onClick={() => setView("graph")}>
            <Network size={12} /> 关系图
          </button>
          <button role="tab" aria-selected={view === "list"} className={cn("wb-tab", view === "list" && "on")} onClick={() => setView("list")}>
            <Rows3 size={12} /> 名册
          </button>
        </div>

        <div className="flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5">
          <span className="text-[11px] text-stone-400">章节</span>
          <ChapterSelect value={chapterStart} onChange={(v) => setRange(v, Math.max(v, chapterEnd))} label="从" />
          <span className="text-[11px] text-stone-400">到</span>
          <ChapterSelect value={chapterEnd} onChange={(v) => setRange(Math.min(v, chapterStart), v)} />
        </div>

        <label className="ml-auto flex w-52 items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 focus-within:ring-2 focus-within:ring-emerald-600/30">
          <Search size={13} className="shrink-0 text-stone-400" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索人物、别名…"
            aria-label="搜索人物"
            className="w-full bg-transparent text-xs text-stone-800 outline-none placeholder:text-stone-400"
          />
        </label>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-[240px_minmax(0,1fr)_380px] gap-3">
        {/* ═══ 左：名册 ═══ */}
        <nav className="wb-card flex min-h-0 flex-col overflow-hidden" aria-label="人物名册">
          <p className="wb-flabel shrink-0 px-3 pb-1.5 pt-3">名册<span className="float-right text-[11px] text-stone-400">{persons.length} 人</span></p>
          <div className="flex shrink-0 flex-wrap gap-1.5 px-3 pb-2">
            {([null, "main", "major", "minor"] as const).map((r) => (
              <button
                key={r ?? "all"}
                onClick={() => setRoleFilter(r)}
                className={cn(
                  "rounded-full border px-2 py-0.5 text-[11px] transition",
                  roleFilter === r
                    ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700"
                    : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]",
                )}
              >
                {r ? ROLE_LABELS[r] : "全部"}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {rosterFiltered.map((p) => (
              <button
                key={p.name}
                onClick={() => setSelected(p.name)}
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30",
                  selected === p.name && "bg-[var(--c-brand-faint)]",
                )}
              >
                <span
                  className={cn(
                    "grid size-[30px] shrink-0 place-items-center rounded-full border font-display text-[13px] font-semibold",
                    selected === p.name
                      ? "border-[var(--c-brand)] bg-[var(--c-brand)] text-white"
                      : "border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]",
                  )}
                >
                  {p.name.slice(0, 1)}
                </span>
                <span className="min-w-0 flex-1">
                  <span className={cn("block truncate text-[13px] font-semibold leading-snug", selected === p.name ? "text-emerald-700" : "text-stone-800")}>
                    {p.name}
                  </span>
                  <span className="block truncate text-[11px] leading-snug text-stone-400">
                    {p.first_chapter === 0 && p.last_chapter === 0
                      ? `${p.role === "main" ? "主角 · " : ""}设定人物`
                      : `${ROLE_LABELS[p.role]} · ${p.chapter_count} 章`}{p.aliases.length > 0 ? ` · 别名 ${p.aliases.length}` : ""}
                  </span>
                </span>
              </button>
            ))}
            {rosterFiltered.length === 0 && (
              <p className="px-2 py-3 text-xs text-stone-400">没有匹配的人物</p>
            )}
          </div>
        </nav>

        {/* ═══ 中：关系图 / 名册表 ═══ */}
        <main className="wb-card relative min-h-0 overflow-hidden">
          {view === "graph" ? (
            <div ref={graphBoxRef} className="relative h-full w-full">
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
                onNodeClick={(node: GraphNode) => setSelected(node.id)}
                onEngineStop={handleEngineStop}
                cooldownTime={2500}
                enableNodeDrag
                minZoom={0.3}
                maxZoom={6}
              />

              {/* 关系类别筛选 chips（叠加在图左上） */}
              <div className="pointer-events-auto absolute left-3 top-3 flex max-w-[70%] flex-wrap gap-1.5">
                {ALL_CATEGORIES.map((cat) => {
                  const hidden = hiddenCategories.has(cat)
                  return (
                    <button
                      key={cat}
                      onClick={() => setHiddenCategories((prev) => {
                        const next = new Set(prev)
                        if (next.has(cat)) next.delete(cat); else next.add(cat)
                        return next
                      })}
                      className={cn(
                        "flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] transition",
                        hidden
                          ? "border-[var(--c-border)] bg-[var(--c-surface)] text-stone-400"
                          : "border-transparent bg-[var(--c-surface)] text-stone-700 shadow-sm",
                      )}
                    >
                      <span className="size-2 rounded-full" style={{ background: hidden ? "var(--c-border)" : categoryColor(cat) }} />
                      {CATEGORY_LABELS[cat]}
                    </button>
                  )
                })}
              </div>

              {/* 换章节软加载提示 */}
              {graphRefreshing && (
                <div
                  className="absolute right-3 top-3 flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1 text-[11px] text-stone-500 shadow-sm"
                  role="status"
                >
                  <Loader2 size={11} className="animate-spin" />
                  {rangeLabel}加载中…
                </div>
              )}

              {/* 图例 */}
              <div className="pointer-events-none absolute bottom-2.5 left-3 flex gap-3 text-[10.5px]" style={{ color: "rgba(120,110,90,0.75)" }}>
                <span>节点大小 = 出场章数</span>
                <span>点击人物 → 右侧档案 · 图聚焦其一度关系</span>
              </div>
            </div>
          ) : (
            <div className="h-full overflow-y-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="sticky top-0 bg-[var(--c-surface)] text-[11px] text-stone-400">
                  <tr className="border-b border-[var(--c-border)]">
                    <th className="px-4 py-2 font-medium">人物</th>
                    <th className="px-3 py-2 font-medium">身份</th>
                    <th className="px-3 py-2 text-right font-medium">出场</th>
                    <th className="px-3 py-2 text-right font-medium">关系</th>
                  </tr>
                </thead>
                <tbody>
                  {listRows.map((n) => (
                    <tr
                      key={n.id}
                      onClick={() => setSelected(n.name)}
                      className={cn(
                        "cursor-pointer border-b border-[var(--c-border)]/60 transition hover:bg-[var(--c-surface-soft)]",
                        selected === n.name && "bg-[var(--c-brand-faint)]",
                      )}
                    >
                      <td className="px-4 py-2 font-medium text-stone-800">{n.name}</td>
                      <td className="px-3 py-2 text-stone-500">{n.org || "—"}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-stone-500">{n.chapter_count > 0 ? `${n.chapter_count} 章` : "设定"}</td>
                      <td className="px-3 py-2 text-right tabular-nums text-stone-500">{degreeOf(n.id)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </main>

        {/* ═══ 右：人物档案（原弹窗内容就地化） ═══ */}
        <aside className="wb-card wb-card--scroll min-h-0 px-4 py-3.5" aria-label="人物档案">
          <PersonProfilePanel
            name={selected}
            summary={selectedSummary}
            profile={profile}
            loading={profileLoading}
            lookView={lookView}
            onLookView={setLookView}
            onSelectPerson={setSelected}
            onOpenTimeline={() => navigate(`/timeline/${novelId}`)}
          />
        </aside>
      </div>
    </div>
  )

  function degreeOf(id: string): number {
    let d = 0
    for (const e of edges) {
      const a = typeof e.source === "string" ? e.source : e.source.id
      const b = typeof e.target === "string" ? e.target : e.target.id
      if (a === id || b === id) d++
    }
    return d
  }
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

// ─── 右栏：人物档案面板 ─────────────────────────────────────────────────────
const REL_STATE_META: Record<string, { text: string; cls: string }> = {
  intimate: { text: "亲密", cls: "bg-pink-100 text-pink-700" },
  family: { text: "血亲", cls: "bg-amber-50 text-amber-800" },
  hierarchical: { text: "主从", cls: "bg-violet-100 text-violet-700" },
  social: { text: "友好", cls: "bg-emerald-50 text-emerald-700" },
  hostile: { text: "敌对", cls: "bg-red-100 text-red-700" },
  other: { text: "其他", cls: "bg-stone-100 text-stone-600" },
}

function PersonProfilePanel({ name, summary, profile, loading, lookView, onLookView, onSelectPerson, onOpenTimeline }: {
  name: string | null
  summary: PersonSummary | null
  profile: PersonProfile | null
  loading: boolean
  lookView: "first" | "evo"
  onLookView: (v: "first" | "evo") => void
  onSelectPerson: (name: string) => void
  onOpenTimeline: () => void
}) {
  if (!name) {
    return (
      <p className="text-xs leading-relaxed text-stone-400">
        在名册或关系图选择一位人物，这里显示他的外貌、关系与经历。
      </p>
    )
  }
  if (loading) {
    return <div className="flex h-24 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  const appearances = [...(profile?.appearances ?? [])].sort(
    (a, b) => (a.chapters[0] ?? 0) - (b.chapters[0] ?? 0),
  )
  const firstLook = appearances[0]
  const hasEvo = appearances.length > 1
  return (
    <>
      {/* 谁 */}
      <div className="flex items-center gap-2">
        <h2 className="font-display text-[17px] font-bold text-stone-900">{name}</h2>
        {summary && (summary.chapter_count > 0 || summary.role === "main") && (
          <span className="rounded-full bg-[var(--c-brand-faint)] px-2 py-0.5 text-[11px] text-emerald-700">
            {ROLE_LABELS[summary.role]}
          </span>
        )}
        {profile?.edit_status === "edited" && (
          <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-700">有人工修正</span>
        )}
      </div>

      {(profile?.aliases.length ?? 0) > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {profile!.aliases.map((a) => (
            <span key={a.name} className="rounded-full bg-[var(--c-surface-soft)] px-2 py-0.5 text-[11px] text-stone-600">
              {a.name}{a.edited ? " · 你改过" : ""}
            </span>
          ))}
        </div>
      )}

      <div className="mt-3 space-y-1 text-xs leading-relaxed">
        {summary && (
          <p className="flex gap-2">
            <span className="w-8 shrink-0 text-stone-400">出场</span>
            <span className="tabular-nums text-stone-600">{summary.first_chapter === 0 && summary.last_chapter === 0 ? "正文未出场" : `${summary.chapter_count} 章（第 ${summary.first_chapter}–${summary.last_chapter} 章）`}</span>
          </p>
        )}
        {summary && (
          <p className="flex gap-2">
            <span className="w-8 shrink-0 text-stone-400">关系</span>
            <span className="tabular-nums text-stone-600">{summary.relation_count} 人 · 伏笔 {summary.foreshadow_count} 条</span>
          </p>
        )}
      </div>

      {/* 外貌：首描 + 演变 */}
      {firstLook && (
        <div className="look-card mt-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[10.5px] tracking-widest text-stone-400">外貌</p>
            {hasEvo && (
              <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] p-px">
                <button
                  onClick={() => onLookView("first")}
                  className={cn("rounded-full px-2.5 py-px text-[10.5px]", lookView === "first" && "bg-[var(--c-brand)] font-semibold text-white")}
                >
                  首次
                </button>
                <button
                  onClick={() => onLookView("evo")}
                  className={cn("rounded-full px-2.5 py-px text-[10.5px]", lookView === "evo" && "bg-[var(--c-brand)] font-semibold text-white")}
                >
                  演变 · {appearances.length} 次
                </button>
              </div>
            )}
          </div>
          {lookView === "first" || !hasEvo ? (
            <>
              <p className="mt-1 font-display text-[13px] leading-[1.8] text-stone-800">{firstLook.description}</p>
              <p className="mt-1 text-[10.5px] text-stone-400">
                {firstLook.chapters[0] === 0 ? "设定档案" : `第 ${firstLook.chapters[0]} 章首次描写`}{firstLook.chapters.length > 1 ? ` · 同描写见 ${firstLook.chapters.length} 章` : ""}
              </p>
            </>
          ) : (
            <div className="mt-1">
              {appearances.map((a, i) => (
                <div key={i} className="flex gap-2.5 border-t border-dashed border-[var(--c-border)] py-2 first:border-none first:pt-0">
                  <span className="h-fit shrink-0 rounded-full bg-[var(--c-brand-faint)] px-2 py-px text-[10.5px] font-semibold text-emerald-700">
                    {a.chapters[0] === 0 ? "设定" : `第${a.chapters[0]}–${a.chapters[a.chapters.length - 1]}章`}
                  </span>
                  <p className="font-display text-[12.5px] leading-[1.75] text-stone-700">{a.description}</p>
                </div>
              ))}
              <p className="mt-1 text-[10.5px] text-stone-400">按章节自动归并的外貌描写 · 每条可回正文查证</p>
            </div>
          )}
        </div>
      )}
      {/* 关系 */}
      {(profile?.relations.length ?? 0) > 0 && (
        <>
          <p className="mt-4 flex items-center gap-1.5 text-[12px] font-semibold text-emerald-700">
            <span className="size-1 rounded-full bg-[var(--c-brand)]" />
            关系
            <span className="ml-auto text-[11px] font-normal text-stone-400">点击切换人物</span>
          </p>
          <div>
            {profile!.relations.map((rel) => {
              const meta = REL_STATE_META[rel.category] ?? REL_STATE_META.other
              const lastStage = rel.stages[rel.stages.length - 1]
              // 第二行：多段关系显示演变链；单段关系显示持续章节范围——每条都有，保持节奏一致
              const evoText = rel.stages.length > 1
                ? rel.stages
                    .map((s) => `${s.relation_type}（${chapterSpanLabel(s.chapters)}）`)
                    .join(" → ")
                : rel.stages.length === 1 && (rel.stages[0].chapters?.length ?? 0) > 0
                  ? chapterSpanLabel(rel.stages[0].chapters)
                  : null
              return (
                <button
                  key={rel.other_person}
                  onClick={() => onSelectPerson(rel.other_person)}
                  className="w-full border-b border-dashed border-[var(--c-border)] px-1.5 py-2 text-left transition last:border-none hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
                >
                  <span className="flex items-center gap-2">
                    <span className="text-[13px] font-semibold text-stone-800">{rel.other_person}</span>
                    <span className={cn("rounded-full px-2 py-px text-[10.5px]", meta.cls)}>
                      {lastStage?.relation_type || meta.text}
                    </span>
                  </span>
                  {evoText && (
                    <span className="mt-0.5 block text-[11px] leading-relaxed text-stone-400">{evoText}</span>
                  )}
                </button>
              )
            })}
          </div>
        </>
      )}

      {/* 经历：默认折叠 */}
      {(profile?.experiences.length ?? 0) > 0 && (
        <details className="group mt-3">
          <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[12px] font-semibold text-emerald-700 [&::-webkit-details-marker]:hidden">
            <ChevronRight size={12} className="shrink-0 transition-transform group-open:rotate-90" />
            经历
            <span className="ml-auto text-[11px] font-normal text-stone-400">{profile!.experiences.length} 条 · 展开</span>
          </summary>
          <div className="mt-1">
            {profile!.experiences.slice(0, 12).map((exp, i) => (
              <div key={i} className="flex gap-2 border-b border-dashed border-[var(--c-border)]/70 py-1.5 text-xs leading-relaxed last:border-none">
                <span className="shrink-0 font-semibold text-emerald-700">第{exp.chapter}章</span>
                <span className="text-stone-600">{exp.summary}</span>
              </div>
            ))}
            {profile!.experiences.length > 12 && (
              <p className="mt-1 text-[11px] text-stone-400">还有 {profile!.experiences.length - 12} 条，去时间线查看全程。</p>
            )}
          </div>
        </details>
      )}

      {/* 关联物品：默认折叠 */}
      {(profile?.items.length ?? 0) > 0 && (
        <details className="group mt-2">
          <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[12px] font-semibold text-emerald-700 [&::-webkit-details-marker]:hidden">
            <ChevronRight size={12} className="shrink-0 transition-transform group-open:rotate-90" />
            关联物品
            <span className="ml-auto text-[11px] font-normal text-stone-400">{profile!.items.length} 件 · 展开</span>
          </summary>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {[...new Set(profile!.items.map((it) => it.item_name))].slice(0, 8).map((itemName) => (
              <span key={itemName} className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-0.5 text-[11px] text-stone-600">
                {itemName}
              </span>
            ))}
          </div>
        </details>
      )}

      {/* 跨页深查阅：跳整页 */}
      <div className="mt-4 flex gap-2 border-t border-dashed border-[var(--c-border)] pt-3">
        <button
          onClick={onOpenTimeline}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5 text-xs text-stone-700 transition hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
        >
          <GitFork size={12} />
          在时间线中查看 {name}
        </button>
      </div>
    </>
  )
}
