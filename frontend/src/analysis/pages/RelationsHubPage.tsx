import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom"
import ForceGraph2D, { type ForceGraphMethods, type LinkObject, type NodeObject } from "react-force-graph-2d"
import { Loader2, Network } from "lucide-react"
import {
  fetchEntityProfile,
  fetchFactionsData,
  fetchGraphData,
  fetchPersons,
  type PersonSummary,
} from "../api/client"
import type { EntityType, PersonProfile } from "../api/types"
import { useWorldActions } from "../app/WorldActionsContext"
import EntityModal from "../components/person/EntityModal"
import { FactionsOverviewPanel } from "../components/relations/FactionsOverviewPanel"
import { PersonFolioInspector } from "../components/relations/PersonFolioInspector"
import {
  buildFactionTopology,
  computePaddedHull,
  type OrgMemberInput,
  type OrgNodeInput,
  type OrgRelationInput,
} from "../lib/factionTopology"
import {
  ALL_CATEGORIES,
  bfsPath,
  CATEGORY_LABELS,
  type GraphEdge,
  type GraphNode,
} from "../lib/graphTypes"
import { cn } from "../lib/utils"
import { RelationsHubToolbar } from "../components/relations/RelationsHubToolbar"
import {
  edgeEndpoints,
  edgeKey,
  readCanvasPalette,
  rectsOverlap,
  type LabelRect,
} from "../lib/relationsGraphUtils"

interface RelationsHubProps {
  initialMode?: "relations" | "factions"
}

export default function RelationsHubPage({ initialMode }: RelationsHubProps) {
  const { novelId } = useParams<{ novelId: string }>()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { skin } = useWorldActions()

  const derivedMode: "relations" | "factions" =
    initialMode ??
    (location.pathname.startsWith("/factions/") || searchParams.get("mode") === "factions"
      ? "factions"
      : "relations")

  const [mode, setMode] = useState<"relations" | "factions">(derivedMode)
  useEffect(() => {
    setMode(derivedMode)
  }, [derivedMode])

  // 图数据 + 人物摘要 + 势力数据
  const [nodes, setNodes] = useState<GraphNode[]>([])
  const [edges, setEdges] = useState<GraphEdge[]>([])
  const [persons, setPersons] = useState<PersonSummary[]>([])
  const [analyzedRange, setAnalyzedRange] = useState<[number, number]>([1, 1])
  const [chapterCap, setChapterCap] = useState<number>(1)

  const [orgs, setOrgs] = useState<OrgNodeInput[]>([])
  const [orgRelations, setOrgRelations] = useState<OrgRelationInput[]>([])
  const [orgMembers, setOrgMembers] = useState<Record<string, OrgMemberInput[]>>({})
  const [selectedOrg, setSelectedOrg] = useState<string | null>(null)

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // 画布交互状态
  const [scope, setScope] = useState<"all" | "ego">("all")
  const [showHulls, setShowHulls] = useState(true)
  const [hiddenCategories, setHiddenCategories] = useState<Set<string>>(new Set())
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [hoverNodeId, setHoverNodeId] = useState<string | null>(null)
  const [selectedEdgeKey, setSelectedEdgeKey] = useState<string | null>(null)
  const [pathStart, setPathStart] = useState<string>("")
  const [pathEnd, setPathEnd] = useState<string>("")

  // 右侧案卷完整 profile 缓存与侧滑弹窗抽屉目标
  const profileCacheRef = useRef<Map<string, PersonProfile>>(new Map())
  const [selectedProfile, setSelectedProfile] = useState<PersonProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [edgeExtraQuote, setEdgeExtraQuote] = useState<{
    key: string
    quote: string
    stages: { chapters: number[]; relation_type: string }[]
  } | null>(null)
  const [drawerTarget, setDrawerTarget] = useState<{
    name: string
    type: EntityType
    initialTab?: "bio" | "rel" | "tl" | "items"
  } | null>(null)

  // 画布容器测量 & 每帧防叠字矩形记录
  const graphWrapRef = useRef<HTMLDivElement | null>(null)
  const graphRef = useRef<ForceGraphMethods<NodeObject<GraphNode>, LinkObject<GraphNode, GraphEdge>> | undefined>(undefined)
  const placedLabelRectsRef = useRef<LabelRect[]>([])
  const [dimensions, setDimensions] = useState({ width: 0, height: 0 })

  useEffect(() => {
    const el = graphWrapRef.current
    if (!el) return
    const update = () => {
      const rect = el.getBoundingClientRect()
      const w = Math.floor(rect.width)
      const h = Math.floor(rect.height)
      setDimensions((prev) => (prev.width === w && prev.height === h ? prev : { width: w, height: h }))
    }
    update()
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", update)
      return () => window.removeEventListener("resize", update)
    }
    const obs = new ResizeObserver(() => update())
    obs.observe(el)
    return () => obs.disconnect()
  }, [mode])

  // 加载全书图数据 + 人物摘要 + 势力数据
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    profileCacheRef.current.clear()
    setSelectedProfile(null)

    void Promise.allSettled([
      fetchGraphData(novelId),
      fetchPersons(novelId),
      fetchFactionsData(novelId),
    ]).then(([graphRes, personsRes, factionsRes]) => {
      if (cancelled) return
      if (graphRes.status === "fulfilled") {
        const g = graphRes.value
        const rawNodes = (g.nodes ?? []) as GraphNode[]
        const rawEdges = (g.edges ?? []) as GraphEdge[]
        setNodes(rawNodes)
        setEdges(rawEdges)
        const range = (g.analyzed_range as [number, number] | undefined) ?? [1, 1]
        const maxCh = Math.max(1, range[1] || 1, ...rawNodes.map((n) => n.chapter_count || 0))
        setAnalyzedRange([Math.max(1, range[0] || 1), maxCh])
        setChapterCap(maxCh)

        const focusParam = searchParams.get("focus")
        if (focusParam && rawNodes.some((n) => n.id === focusParam)) {
          setSelectedNodeId(focusParam)
        } else if (rawNodes.length > 0) {
          setSelectedNodeId((prev) => (prev && rawNodes.some((n) => n.id === prev) ? prev : rawNodes[0].id))
        }
      } else {
        setError("关系图谱加载失败")
      }

      if (personsRes.status === "fulfilled") {
        setPersons(personsRes.value.persons ?? [])
      }

      if (factionsRes.status === "fulfilled") {
        const f = factionsRes.value
        setOrgs((f.orgs as OrgNodeInput[]) ?? [])
        setOrgRelations((f.relations as OrgRelationInput[]) ?? [])
        setOrgMembers((f.members as Record<string, OrgMemberInput[]>) ?? {})
      }
      setLoading(false)
    })

    return () => {
      cancelled = true
    }
  }, [novelId])

  useEffect(() => {
    const focusParam = searchParams.get("focus")
    if (focusParam && nodes.some((n) => n.id === focusParam)) {
      setSelectedNodeId(focusParam)
      setSelectedEdgeKey(null)
      setMode("relations")
    }
  }, [searchParams, nodes])

  // 按需为选中人物加载完整案卷（供侧栏直接查看 物品归并 / 阶段演变 / 经历）
  useEffect(() => {
    if (!novelId || !selectedNodeId) {
      setSelectedProfile(null)
      return
    }
    const cached = profileCacheRef.current.get(selectedNodeId)
    if (cached) {
      setSelectedProfile(cached)
      return
    }
    let cancelled = false
    setSelectedProfile(null)
    setProfileLoading(true)
    Promise.resolve(fetchEntityProfile(novelId, selectedNodeId, "person"))
      .then((res) => {
        if (cancelled) return
        const prof = res as unknown as PersonProfile | undefined
        if (prof && prof.type === "person") {
          profileCacheRef.current.set(selectedNodeId, prof)
          setSelectedProfile(prof)
        } else {
          setSelectedProfile(null)
        }
      })
      .catch(() => {
        if (!cancelled) setSelectedProfile(null)
      })
      .finally(() => {
        if (!cancelled) setProfileLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId, selectedNodeId])

  const [skinTick, setSkinTick] = useState(0)
  useEffect(() => {
    if (typeof MutationObserver === "undefined" || !document?.documentElement) return
    const obs = new MutationObserver(() => setSkinTick((n) => n + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-skin"] })
    return () => obs.disconnect()
  }, [])

  const palette = useMemo(() => {
    void skin
    void skinTick
    return readCanvasPalette()
  }, [skin, skinTick])

  const personByName = useMemo(() => new Map(persons.map((p) => [p.name, p])), [persons])

  const chapterNodes = useMemo(() => {
    const minVisible = nodes.filter((n) => (n.first_chapter ?? 0) <= chapterCap)
    return minVisible.length > 0 || nodes.length === 0 ? minVisible : nodes
  }, [nodes, chapterCap])

  const chapterNodeIds = useMemo(() => new Set(chapterNodes.map((n) => n.id)), [chapterNodes])

  const rawChapterEdges = useMemo(() => {
    return edges.filter((e) => {
      const { source, target } = edgeEndpoints(e)
      if (!chapterNodeIds.has(source) || !chapterNodeIds.has(target)) return false
      const firstCh = e.first_chapter ?? (e.chapters.length ? Math.min(...e.chapters) : 0)
      return firstCh <= chapterCap
    })
  }, [edges, chapterNodeIds, chapterCap])

  const visibleEdges = useMemo(() => {
    const filtered = rawChapterEdges.filter((e) => !hiddenCategories.has(e.category || "other"))
    // 权重高、章次多的边排前面，以便防叠字标签策略优先保留核心关系文案
    return [...filtered].sort((a, b) => (b.weight || 0) - (a.weight || 0))
  }, [rawChapterEdges, hiddenCategories])

  const presentCategories = useMemo(() => {
    const counts = new Map<string, number>()
    for (const e of rawChapterEdges) {
      const cat = e.category || "other"
      counts.set(cat, (counts.get(cat) ?? 0) + 1)
    }
    return ALL_CATEGORIES.filter((c) => (counts.get(c) ?? 0) > 0).map((c) => ({
      category: c,
      count: counts.get(c) ?? 0,
      label: CATEGORY_LABELS[c] ?? c,
    }))
  }, [rawChapterEdges])

  const { degreeMap, unlinkedNodes, hasLinkedNodes } = useMemo(() => {
    const deg = new Map<string, number>()
    for (const n of chapterNodes) deg.set(n.id, 0)
    for (const e of visibleEdges) {
      const { source, target } = edgeEndpoints(e)
      deg.set(source, (deg.get(source) ?? 0) + 1)
      deg.set(target, (deg.get(target) ?? 0) + 1)
    }
    const isolated = chapterNodes.filter((n) => (deg.get(n.id) ?? 0) === 0)
    return { degreeMap: deg, unlinkedNodes: isolated, hasLinkedNodes: isolated.length < chapterNodes.length }
  }, [chapterNodes, visibleEdges])

  // 组织 + 宗族聚簇与跨阵营桥梁（同时跟随 chapterCap 与图画布范围变化）
  const topology = useMemo(
    () => buildFactionTopology(orgs, orgMembers, orgRelations, chapterNodes, rawChapterEdges),
    [orgs, orgMembers, orgRelations, chapterNodes, rawChapterEdges],
  )

  const filteredNodes = chapterNodes

  const graphData = useMemo(
    () => ({
      nodes: filteredNodes,
      links: visibleEdges,
    }),
    [filteredNodes, visibleEdges],
  )

  const egoSet = useMemo(() => {
    const focusTarget = hoverNodeId || (scope === "ego" ? selectedNodeId : null)
    if (!focusTarget) return null
    const set = new Set<string>([focusTarget])
    for (const e of visibleEdges) {
      const { source, target } = edgeEndpoints(e)
      if (source === focusTarget) set.add(target)
      if (target === focusTarget) set.add(source)
    }
    return set
  }, [hoverNodeId, scope, selectedNodeId, visibleEdges])

  const activePath = useMemo(() => {
    if (!pathStart || !pathEnd || pathStart === pathEnd) return []
    return bfsPath(chapterNodeIds, visibleEdges, pathStart, pathEnd)
  }, [chapterNodeIds, visibleEdges, pathStart, pathEnd])

  const pathNodeSet = useMemo(() => new Set(activePath), [activePath])
  const pathEdgeSet = useMemo(() => {
    const set = new Set<string>()
    for (let i = 0; i < activePath.length - 1; i++) {
      set.add(edgeKey(activePath[i], activePath[i + 1]))
    }
    return set
  }, [activePath])

  // 力场参数与碰撞分离：防止核心枢纽人物周围叠成团，并将无连线孤点停在外环而不撑大 zoomToFit
  useEffect(() => {
    const fg = graphRef.current
    if (!fg || filteredNodes.length === 0 || dimensions.width === 0 || mode !== "relations") return
    const count = filteredNodes.length

    const charge = fg.d3Force("charge")
    if (charge && typeof charge.strength === "function") {
      const base = count <= 12 ? -250 : count <= 40 ? -240 : count <= 90 ? -185 : -150
      charge.strength((node: GraphNode) => {
        const deg = degreeMap.get(node.id) ?? 0
        return deg === 0 ? base * 0.22 : base - Math.min(deg, 12) * 10
      })
    }
    const linkForce = fg.d3Force("link")
    if (linkForce && typeof linkForce.distance === "function") {
      linkForce.distance(count <= 12 ? 108 : count <= 40 ? 96 : 80)
    }

    const containRadius = count <= 12 ? 124 : Math.max(168, Math.sqrt(count) * 44)
    interface SimNode { id?: string; x?: number; y?: number; vx?: number; vy?: number }
    let simNodes: SimNode[] = []

    const collideAndContain = Object.assign(
      (alpha: number) => {
        // 1. 节点碰撞推开，确保人物名称与周边半径不挤压
        for (let i = 0; i < simNodes.length; i++) {
          const a = simNodes[i]
          const degA = a.id ? (degreeMap.get(a.id) ?? 0) : 0
          const ra = 22 + Math.min(degA, 8) * 1.6
          for (let j = i + 1; j < simNodes.length; j++) {
            const b = simNodes[j]
            const degB = b.id ? (degreeMap.get(b.id) ?? 0) : 0
            const rb = 22 + Math.min(degB, 8) * 1.6
            const dx = (b.x || 0) - (a.x || 0)
            const dy = (b.y || 0) - (a.y || 0)
            const dist = Math.hypot(dx, dy) || 0.01
            const minDist = ra + rb
            if (dist < minDist) {
              const push = ((minDist - dist) / dist) * 0.36 * alpha
              a.vx = (a.vx || 0) - dx * push
              a.vy = (a.vy || 0) - dy * push
              b.vx = (b.vx || 0) + dx * push
              b.vy = (b.vy || 0) + dy * push
            }
          }
        }
        // 2. 边界收敛：孤点严格留在视口可读内圈，避免飘到左侧边缘被裁切（如王二胡子）
        for (const n of simNodes) {
          const x = n.x || 0
          const y = n.y || 0
          const dist = Math.hypot(x, y)
          const deg = n.id ? (degreeMap.get(n.id) ?? 0) : 1
          const cap = deg === 0 ? containRadius * 0.68 : containRadius
          if (dist > cap) {
            const k = ((dist - cap) / (dist || 1)) * (deg === 0 ? 0.16 : 0.09) * alpha
            n.vx = (n.vx || 0) - x * k
            n.vy = (n.vy || 0) - y * k
          }
        }
      },
      { initialize: (list: SimNode[]) => { simNodes = list } },
    )
    fg.d3Force("containment", collideAndContain as never)
    if (typeof fg.d3ReheatSimulation === "function") fg.d3ReheatSimulation()
  }, [filteredNodes, visibleEdges, dimensions.width, degreeMap, mode])

  const fitView = useCallback(() => {
    if (dimensions.width <= 0 || dimensions.height <= 0) return
    const pad = dimensions.width >= 900 ? 104 : 80
    // 兼顾孤立节点在内时，用较大 pad 做全体定标；若孤立节点极多再聚焦连通核心
    const fewIsolated = unlinkedNodes.length <= 5
    graphRef.current?.zoomToFit(
      340,
      pad,
      !fewIsolated && hasLinkedNodes ? (n) => (degreeMap.get(String(n.id)) ?? 0) > 0 : undefined,
    )
  }, [dimensions.width, dimensions.height, hasLinkedNodes, degreeMap, unlinkedNodes.length])

  useEffect(() => {
    if (mode !== "relations" || dimensions.width === 0 || filteredNodes.length === 0) return
    const t = window.setTimeout(() => fitView(), 360)
    return () => window.clearTimeout(t)
  }, [mode, dimensions.width, filteredNodes.length, fitView])

  const focusAndCenterNode = useCallback(
    (nodeId: string) => {
      setSelectedNodeId(nodeId)
      setSelectedEdgeKey(null)
      setMode("relations")
      const target = nodes.find((n) => n.id === nodeId)
      if (target && target.x != null && target.y != null) {
        graphRef.current?.centerAt(target.x, target.y, 400)
      }
    },
    [nodes],
  )

  const activeEdge = useMemo(() => {
    if (!selectedEdgeKey) return null
    return (
      visibleEdges.find((e) => {
        const { source, target } = edgeEndpoints(e)
        return edgeKey(source, target) === selectedEdgeKey
      }) ?? null
    )
  }, [selectedEdgeKey, visibleEdges])

  useEffect(() => {
    if (!novelId || !activeEdge) {
      setEdgeExtraQuote(null)
      return
    }
    const { source, target } = edgeEndpoints(activeEdge)
    const key = edgeKey(source, target)
    if (activeEdge.sample_evidence) {
      setEdgeExtraQuote(null)
      return
    }

    const extractFromProfile = (prof: PersonProfile, other: string) => {
      const rel = prof.relations.find((r) => r.other_person === other)
      const stages = rel?.stages ?? []
      const quote =
        stages.find((s) => s.evidence || s.evidences?.[0])?.evidence ||
        stages.find((s) => s.evidences?.[0])?.evidences?.[0] ||
        ""
      setEdgeExtraQuote({
        key,
        quote,
        stages: stages.map((s) => ({ chapters: s.chapters, relation_type: s.relation_type })),
      })
    }

    const cached = profileCacheRef.current.get(source)
    if (cached) {
      extractFromProfile(cached, target)
      return
    }
    let cancelled = false
    Promise.resolve(fetchEntityProfile(novelId, source, "person"))
      .then((res) => {
        if (cancelled) return
        const prof = res as unknown as PersonProfile | undefined
        if (prof?.type === "person") {
          profileCacheRef.current.set(source, prof)
          extractFromProfile(prof, target)
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [novelId, activeEdge])

  // 每帧前置绘制：1. 重置防叠字矩形列表；2. 若开启聚簇境界且存在群体，绘制柔和的纸墨阵营底域
  const handleRenderFramePre = useCallback(
    (ctx: CanvasRenderingContext2D, globalScale: number) => {
      placedLabelRectsRef.current = []
      if (!showHulls || egoSet !== null || topology.nodePrimaryCluster.size === 0) return

      const groups = new Map<string, { label: string; color: string; pts: { x: number; y: number }[] }>()
      for (const n of filteredNodes) {
        if (n.x == null || n.y == null) continue
        if ((degreeMap.get(n.id) ?? 0) === 0) continue
        const cInfo = topology.nodePrimaryCluster.get(n.id)
        if (!cInfo) continue
        const bucket = groups.get(cInfo.id) ?? { label: cInfo.label, color: cInfo.color, pts: [] }
        bucket.pts.push({ x: n.x, y: n.y })
        groups.set(cInfo.id, bucket)
      }

      for (const grp of groups.values()) {
        if (grp.pts.length < 2) continue
        const hull = computePaddedHull(grp.pts, 26)
        if (hull.length < 3) continue
        ctx.save()
        ctx.beginPath()
        ctx.moveTo(hull[0].x, hull[0].y)
        for (let i = 1; i < hull.length; i++) {
          ctx.lineTo(hull[i].x, hull[i].y)
        }
        ctx.closePath()
        ctx.globalAlpha = 0.065
        ctx.fillStyle = grp.color
        ctx.fill()
        ctx.globalAlpha = 0.34
        ctx.strokeStyle = grp.color
        ctx.lineWidth = 1.1 / globalScale
        ctx.setLineDash([4 / globalScale, 3 / globalScale])
        ctx.stroke()
        ctx.setLineDash([])

        // 在聚簇最顶点轻标一行小组名
        const topPt = hull.reduce((best, p) => (p.y < best.y ? p : best), hull[0])
        const fs = Math.max(9.5 / globalScale, 2.8)
        ctx.font = `600 ${fs}px PingFang SC, sans-serif`
        ctx.textAlign = "center"
        ctx.textBaseline = "bottom"
        ctx.globalAlpha = 0.72
        ctx.fillStyle = grp.color
        ctx.fillText(grp.label, topPt.x, topPt.y - 4 / globalScale)
        ctx.restore()
      }
    },
    [showHulls, egoSet, topology.nodePrimaryCluster, filteredNodes, degreeMap],
  )

  const paintNode = useCallback(
    (rawNode: NodeObject<GraphNode>, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const node = rawNode as GraphNode
      if (node.x == null || node.y == null) return
      const isSelected = selectedNodeId === node.id && !selectedEdgeKey
      const inPath = pathNodeSet.has(node.id)
      const hasPath = activePath.length > 0
      const solidHighlight = hasPath ? inPath : isSelected
      const showHalo = hasPath ? inPath : isSelected || node.layer === "core"
      const isUnlinked = (degreeMap.get(node.id) ?? 0) === 0
      const dimmed = hasPath
        ? !inPath && !isSelected
        : egoSet !== null && !egoSet.has(node.id)

      const baseR = 5.5 + Math.min(Math.sqrt(Math.max(1, node.chapter_count)) * 1.45, 7.5)
      const r = solidHighlight ? baseR + 1.5 : baseR
      const { x, y } = node

      ctx.save()
      ctx.globalAlpha = dimmed ? 0.25 : 1

      if (showHalo) {
        ctx.beginPath()
        ctx.setLineDash([3 / globalScale, 2.5 / globalScale])
        ctx.strokeStyle = palette.brand
        ctx.lineWidth = 1.2 / globalScale
        ctx.arc(x, y, r + 3.5 / globalScale, 0, 2 * Math.PI)
        ctx.stroke()
        ctx.setLineDash([])
      }

      ctx.beginPath()
      if (isUnlinked && !solidHighlight) {
        ctx.setLineDash([3 / globalScale, 2.5 / globalScale])
      }
      ctx.arc(x, y, r, 0, 2 * Math.PI)
      ctx.fillStyle = solidHighlight ? palette.brand : palette.surface
      ctx.fill()
      ctx.strokeStyle = solidHighlight
        ? palette.brand
        : isSelected
          ? palette.brand
          : isUnlinked
            ? palette.borderStrong
            : palette.textSoft
      ctx.lineWidth = (solidHighlight || isSelected ? 2 : 1.2) / globalScale
      ctx.stroke()
      ctx.setLineDash([])

      const sealSize = Math.max(4.5, Math.min(11, r * 0.92))
      ctx.font = `700 ${sealSize}px "Source Han Serif SC", "Songti SC", serif`
      ctx.textAlign = "center"
      ctx.textBaseline = "middle"
      ctx.fillStyle = solidHighlight ? palette.brandOn : palette.brand
      ctx.fillText(node.name.slice(0, 1), x, y + 0.3)

      const fontSize = Math.max(11 / globalScale, 3.2)
      ctx.font = `${solidHighlight || isSelected ? 600 : 500} ${fontSize}px PingFang SC, sans-serif`
      ctx.textAlign = "center"
      ctx.textBaseline = "top"
      const label = node.name
      const labelY = y + r + 3.5 / globalScale
      const w = ctx.measureText(label).width
      const padX = 2.5 / globalScale
      const labelBox: LabelRect = {
        x1: x - w / 2 - padX,
        y1: labelY - 1 / globalScale,
        x2: x + w / 2 + padX,
        y2: labelY + fontSize + 1 / globalScale,
      }
      // 占位注册：使随后绘制或低优先级的连线标签不会盖住人物名
      placedLabelRectsRef.current.push(labelBox)

      if (solidHighlight || isSelected || hoverNodeId === node.id || globalScale >= 1.1) {
        ctx.fillStyle = palette.surface
        ctx.fillRect(labelBox.x1, labelBox.y1, w + padX * 2, fontSize + 2 / globalScale)
      }
      ctx.fillStyle = solidHighlight || isSelected ? palette.brand : palette.text
      ctx.fillText(label, x, labelY)
      ctx.restore()
    },
    [selectedNodeId, selectedEdgeKey, pathNodeSet, degreeMap, activePath.length, egoSet, palette, hoverNodeId],
  )

  const paintLink = useCallback(
    (rawEdge: LinkObject<GraphNode, GraphEdge>, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const edge = rawEdge as GraphEdge
      const srcObj = typeof edge.source === "string" ? null : edge.source
      const tgtObj = typeof edge.target === "string" ? null : edge.target
      if (!srcObj || !tgtObj || srcObj.x == null || srcObj.y == null || tgtObj.x == null || tgtObj.y == null) return

      const k = edgeKey(srcObj.id, tgtObj.id)
      const isEdgeSelected = selectedEdgeKey === k
      const inPath = pathEdgeSet.has(k)
      const isHoveredEdge = hoverNodeId ? srcObj.id === hoverNodeId || tgtObj.id === hoverNodeId : false
      const isAdjacentToSelected = selectedNodeId
        ? srcObj.id === selectedNodeId || tgtObj.id === selectedNodeId
        : false
      const dimmed =
        (activePath.length > 0 && !inPath) ||
        (egoSet !== null && !(egoSet.has(srcObj.id) && egoSet.has(tgtObj.id)))

      const baseColor = palette.categoryColors[edge.category || "other"] ?? palette.textMute
      const strokeColor = isEdgeSelected || inPath ? palette.brand : baseColor

      ctx.save()
      ctx.globalAlpha = dimmed ? 0.2 : isEdgeSelected || inPath || isHoveredEdge ? 0.96 : 0.72
      ctx.beginPath()
      ctx.moveTo(srcObj.x, srcObj.y)
      ctx.lineTo(tgtObj.x, tgtObj.y)
      ctx.strokeStyle = strokeColor
      ctx.lineWidth = (isEdgeSelected || inPath || isHoveredEdge ? 2.4 : 1.35) / globalScale
      ctx.stroke()

      // 克制标牌原则：仅当选中边 / 路径边 / 悬停邻居边 / 或缩放足够放大且不发生白框重叠时绘制边标
      const candidateLabel =
        isEdgeSelected ||
        inPath ||
        isHoveredEdge ||
        (!hoverNodeId && isAdjacentToSelected && !selectedEdgeKey) ||
        (!dimmed && globalScale >= 1.55)

      if (candidateLabel && !dimmed) {
        const labelText = edge.relation_type || CATEGORY_LABELS[edge.category || "other"] || ""
        if (labelText) {
          const mx = (srcObj.x + tgtObj.x) / 2
          const my = (srcObj.y + tgtObj.y) / 2
          const fs = Math.max(9.5 / globalScale, 2.8)
          ctx.font = `600 ${fs}px PingFang SC, sans-serif`
          const w = ctx.measureText(labelText).width
          const padX = 4 / globalScale
          const padY = 2 / globalScale
          const rect: LabelRect = {
            x1: mx - w / 2 - padX,
            y1: my - fs / 2 - padY,
            x2: mx + w / 2 + padX,
            y2: my + fs / 2 + padY,
          }
          const forceShow = isEdgeSelected || inPath
          const collides = !forceShow && placedLabelRectsRef.current.some((r) => rectsOverlap(rect, r))
          if (!collides) {
            placedLabelRectsRef.current.push(rect)
            ctx.textAlign = "center"
            ctx.textBaseline = "middle"
            ctx.fillStyle = palette.surface
            ctx.fillRect(rect.x1, rect.y1, w + padX * 2, fs + padY * 2)
            ctx.strokeStyle = isEdgeSelected || inPath ? palette.brand : palette.borderStrong
            ctx.lineWidth = 0.8 / globalScale
            ctx.strokeRect(rect.x1, rect.y1, w + padX * 2, fs + padY * 2)
            ctx.fillStyle = isEdgeSelected || inPath ? palette.brand : palette.textSoft
            ctx.fillText(labelText, mx, my)
          }
        }
      }
      ctx.restore()
    },
    [selectedEdgeKey, pathEdgeSet, selectedNodeId, hoverNodeId, activePath.length, egoSet, palette],
  )

  const handleModeSwitch = (next: "relations" | "factions") => {
    setMode(next)
    if (novelId) {
      if (next === "factions") navigate(`/factions/${novelId}`, { replace: true })
      else navigate(`/graph/${novelId}`, { replace: true })
    }
  }

  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null
  const selectedSummary = selectedNode ? personByName.get(selectedNode.id) ?? null : null
  const selectedNodeEdges = useMemo(() => {
    if (!selectedNode) return []
    return visibleEdges.filter((e) => {
      const { source, target } = edgeEndpoints(e)
      return source === selectedNode.id || target === selectedNode.id
    })
  }, [selectedNode, visibleEdges])

  const selectedMemberGroups = useMemo(() => {
    if (!selectedNode) return []
    return topology.populatedGroups.filter((g) => g.members.some((m) => m.name === selectedNode.id))
  }, [topology.populatedGroups, selectedNode])

  const pathOptions = useMemo(
    () => chapterNodes.map((n) => ({ value: n.id, label: n.name })),
    [chapterNodes],
  )

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--c-bg)]">
      <RelationsHubToolbar
        mode={mode}
        onModeSwitch={handleModeSwitch}
        scope={scope}
        onScopeChange={setScope}
        showHulls={showHulls}
        hasClusters={topology.nodePrimaryCluster.size > 0}
        onToggleHulls={() => setShowHulls((v) => !v)}
        pathOptions={pathOptions}
        pathStart={pathStart}
        pathEnd={pathEnd}
        onPathStartChange={setPathStart}
        onPathEndChange={setPathEnd}
        onClearPath={() => {
          setPathStart("")
          setPathEnd("")
        }}
        nodeCount={chapterNodes.length}
        edgeCount={visibleEdges.length}
        activePath={activePath}
        groupCount={topology.populatedGroups.length}
        onFitView={fitView}
      />

      {/* 主区域：左画布 + 右持久化案卷栏（窄屏下安全折叠为上下单列） */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_328px] min-[1400px]:grid-cols-[minmax(0,1fr)_364px]">
        <div ref={graphWrapRef} className="relative min-h-[380px] min-w-0 overflow-hidden bg-[var(--c-bg)] lg:min-h-0">
          {loading ? (
            <div className="flex h-full items-center justify-center gap-2 text-xs text-[var(--c-text-mute)]">
              <Loader2 size={16} className="animate-spin text-[var(--c-brand)]" />
              正在构建全书关系网络…
            </div>
          ) : error ? (
            <div className="flex h-full items-center justify-center text-xs text-red-500">
              {error}
            </div>
          ) : mode === "relations" ? (
            <>
              {filteredNodes.length === 0 ? (
                <div className="flex h-full flex-col items-center justify-center gap-2 text-[var(--c-text-mute)]">
                  <Network size={24} />
                  <p className="text-xs">当前章节范围还没有抽取到人物节点，写入更多章节并同步记忆后展示。</p>
                </div>
              ) : (
                dimensions.width > 0 && dimensions.height > 0 && (
                  <ForceGraph2D
                    ref={graphRef}
                    graphData={graphData}
                    width={dimensions.width}
                    height={dimensions.height}
                    backgroundColor="rgba(0,0,0,0)"
                    nodeRelSize={5}
                    onRenderFramePre={handleRenderFramePre}
                    nodeCanvasObject={paintNode}
                    nodePointerAreaPaint={(rawNode, color, ctx) => {
                      const n = rawNode as GraphNode
                      if (n.x == null || n.y == null) return
                      const r = 8 + Math.min(Math.sqrt(Math.max(1, n.chapter_count)) * 1.45, 7.5)
                      ctx.fillStyle = color
                      ctx.beginPath()
                      ctx.arc(n.x, n.y, r, 0, 2 * Math.PI)
                      ctx.fill()
                    }}
                    linkCanvasObject={paintLink}
                    linkWidth={4}
                    linkColor={() => "rgba(0,0,0,0)"}
                    onNodeClick={(node) => {
                      const n = node as GraphNode
                      setSelectedNodeId(n.id)
                      setSelectedEdgeKey(null)
                    }}
                    onNodeHover={(node) => setHoverNodeId(node ? (node as GraphNode).id : null)}
                    onLinkClick={(link) => {
                      const { source, target } = edgeEndpoints(link as GraphEdge)
                      setSelectedEdgeKey(edgeKey(source, target))
                    }}
                    onBackgroundClick={() => setSelectedEdgeKey(null)}
                    onEngineStop={fitView}
                    cooldownTime={1600}
                    minZoom={0.35}
                    maxZoom={5}
                  />
                )
              )}

              {presentCategories.length > 0 && (
                <div className="pointer-events-auto absolute left-4 top-3.5 z-10 flex max-w-[calc(100%-32px)] flex-wrap gap-1.5">
                  {presentCategories.map((c) => {
                    const off = hiddenCategories.has(c.category)
                    return (
                      <button
                        key={c.category}
                        type="button"
                        onClick={() =>
                          setHiddenCategories((prev) => {
                            const next = new Set(prev)
                            if (next.has(c.category)) next.delete(c.category)
                            else next.add(c.category)
                            return next
                          })
                        }
                        className={cn(
                          "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] transition",
                          off
                            ? "border-[var(--c-border)] bg-[var(--c-surface)]/80 text-[var(--c-text-mute)] opacity-60"
                            : "border-[var(--c-border-strong)] bg-[var(--c-surface)]/95 text-[var(--c-text)] shadow-2xs",
                        )}
                      >
                        <span
                          className="size-2 rounded-full"
                          style={{ background: palette.categoryColors[c.category] ?? palette.textMute }}
                        />
                        {c.label} ({c.count})
                      </button>
                    )
                  })}
                </div>
              )}

              <div className="pointer-events-auto absolute bottom-3.5 left-4 z-10 flex max-w-[54%] flex-wrap items-center gap-1.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]/95 px-3 py-1.5 text-[11.5px] shadow-xs backdrop-blur-xs">
                {unlinkedNodes.length > 0 ? (
                  <>
                    <span className="text-[var(--c-text-mute)]">待连线人物：</span>
                    {unlinkedNodes.slice(0, 6).map((u) => (
                      <button
                        key={u.id}
                        type="button"
                        onClick={() => focusAndCenterNode(u.id)}
                        className={cn(
                          "rounded-md border px-2 py-0.5 text-[11px] transition",
                          selectedNodeId === u.id
                            ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-semibold text-[var(--c-brand-hover)]"
                            : "border-dashed border-[var(--c-border-strong)] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)] hover:border-[var(--c-brand)] hover:text-[var(--c-text)]",
                        )}
                      >
                        {u.id}
                      </button>
                    ))}
                    {unlinkedNodes.length > 6 && (
                      <span className="text-[var(--c-text-mute)]">等 {unlinkedNodes.length} 人</span>
                    )}
                  </>
                ) : (
                  <span className="text-[var(--c-text-mute)]">当前范围人物已全部建立互动连线</span>
                )}
              </div>

              {analyzedRange[1] > 1 && (
                <div className="pointer-events-auto absolute bottom-3.5 right-4 z-10 flex items-center gap-2.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]/95 px-3 py-1.5 text-[11.5px] shadow-xs backdrop-blur-xs">
                  <span className="text-[var(--c-text-mute)]">时间推进 · 截止</span>
                  <input
                    type="range"
                    min={analyzedRange[0]}
                    max={analyzedRange[1]}
                    value={chapterCap}
                    onChange={(e) => setChapterCap(Number(e.target.value))}
                    aria-label="截止章节范围"
                    className="h-1 w-28 accent-[var(--c-brand)]"
                  />
                  <strong className="min-w-[46px] text-right font-semibold tabular-nums text-[var(--c-text)]">
                    第 {chapterCap} 章
                  </strong>
                </div>
              )}
            </>
          ) : (
            <FactionsOverviewPanel
              populatedGroups={topology.populatedGroups}
              archivedOrgs={topology.archivedOrgs}
              bridges={topology.bridges}
              selectedOrg={selectedOrg}
              selectedPersonId={selectedNodeId}
              onSelectOrg={setSelectedOrg}
              onFocusPerson={focusAndCenterNode}
            />
          )}
        </div>

        {/* 右侧：持久化案卷 Inspector */}
        <aside
          className="flex min-h-0 flex-col gap-3.5 overflow-y-auto overscroll-contain border-l border-[var(--c-border)] bg-[var(--c-surface)] p-5"
          aria-label="图谱关系详情"
        >
          {mode === "factions" ? (
            (() => {
              const activeGroup = selectedOrg
                ? topology.populatedGroups.find((g) => g.id === selectedOrg) ?? null
                : null
              const relatedBridges = selectedOrg
                ? topology.bridges.filter((b) => b.from === selectedOrg || b.to === selectedOrg)
                : topology.bridges
              // 统计横跨多个阵营的关键枢纽人物
              const groupMembershipCount = new Map<string, string[]>()
              for (const g of topology.populatedGroups) {
                for (const m of g.members) {
                  const arr = groupMembershipCount.get(m.name) ?? []
                  if (!arr.includes(g.id)) arr.push(g.id)
                  groupMembershipCount.set(m.name, arr)
                }
              }
              const hubCharacters = Array.from(groupMembershipCount.entries())
                .filter(([, gs]) => gs.length >= 2)
                .sort((a, b) => b[1].length - a[1].length)

              return (
                <>
                  <div>
                    <span className="inline-block rounded-full bg-[var(--c-brand-faint)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-brand-hover)]">
                      {activeGroup ? activeGroup.type : "势力结构分析"}
                    </span>
                    <h2 className="font-display mt-2 text-xl font-bold text-[var(--c-text)]">
                      {selectedOrg || "跨阵营纽带与核心成员"}
                    </h2>
                    <p className="mt-1 text-xs text-[var(--c-text-mute)]">
                      {activeGroup
                        ? `共 ${activeGroup.memberCount} 位有效成员；点击人物即可切入个人关系案卷。`
                        : `已收拢 ${topology.archivedOrgs.length} 条空场所噪点；右侧直接呈现实质串联起各单位的枢纽人物与往来。`}
                    </p>
                  </div>

                  {activeGroup ? (
                    <div className="rounded-xl border border-[var(--c-brand)] bg-[var(--c-brand-faint)]/35 p-3.5">
                      <div className="mb-2 text-xs font-semibold text-[var(--c-text)]">成员与职务</div>
                      <div className="flex flex-wrap gap-1.5">
                        {activeGroup.members.map((m) => (
                          <button
                            key={m.name}
                            type="button"
                            onClick={() => focusAndCenterNode(m.name)}
                            className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1 text-xs text-[var(--c-text)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                          >
                            <strong>{m.name}</strong>
                            {m.role && <span className="ml-1 text-[11px] text-[var(--c-text-mute)]">· {m.role}</span>}
                          </button>
                        ))}
                      </div>
                      <button
                        type="button"
                        onClick={() => setSelectedOrg(null)}
                        className="mt-3 text-[11.5px] font-medium text-[var(--c-brand-hover)] hover:underline"
                      >
                        ← 返回跨阵营总览
                      </button>
                    </div>
                  ) : (
                    hubCharacters.length > 0 && (
                      <div className="space-y-2">
                        <div className="text-xs font-semibold text-[var(--c-text-mute)]">跨界枢纽人物 ({hubCharacters.length})</div>
                        {hubCharacters.slice(0, 6).map(([personName, orgList]) => (
                          <button
                            key={personName}
                            type="button"
                            onClick={() => focusAndCenterNode(personName)}
                            className="block w-full rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3 text-left transition hover:border-[var(--c-brand)] hover:bg-[var(--c-surface)]"
                          >
                            <div className="flex items-center justify-between">
                              <strong className="text-[13px] text-[var(--c-text)]">{personName}</strong>
                              <span className="rounded bg-[var(--c-brand-faint)] px-1.5 py-0.5 text-[10.5px] tabular-nums text-[var(--c-brand-hover)]">
                                跨 {orgList.length} 组
                              </span>
                            </div>
                            <div className="mt-1 text-[11px] text-[var(--c-text-soft)]">
                              {orgList.join(" · ")}
                            </div>
                          </button>
                        ))}
                      </div>
                    )
                  )}

                  {relatedBridges.length > 0 && (
                    <div className="border-t border-[var(--c-border)] pt-3">
                      <div className="mb-2 text-xs font-semibold text-[var(--c-text-mute)]">
                        {selectedOrg ? `「${selectedOrg}」对外关联` : `跨阵营往来 (${relatedBridges.length})`}
                      </div>
                      <div className="space-y-1.5">
                        {relatedBridges.slice(0, 10).map((b) => (
                          <div key={b.id} className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-3 py-2 text-xs">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold text-[var(--c-text)]">{b.from}</span>
                              <span className="text-[var(--c-brand)]">↔</span>
                              <span className="font-semibold text-[var(--c-text)]">{b.to}</span>
                            </div>
                            <div className="mt-0.5 text-[11px] text-[var(--c-text-soft)]">{b.label}</div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </>
              )
            })()
          ) : activeEdge ? (
            (() => {
              const { source, target } = edgeEndpoints(activeEdge)
              const key = edgeKey(source, target)
              const fetched = edgeExtraQuote?.key === key ? edgeExtraQuote : null
              const quote = activeEdge.sample_evidence || fetched?.quote || ""
              const stages = activeEdge.all_types?.length
                ? activeEdge.all_types
                : [activeEdge.relation_type]
              return (
                <>
                  <div>
                    <span className="inline-block rounded-full bg-[var(--c-brand-faint)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-brand-hover)]">
                      双人关系演进
                    </span>
                    <h2 className="font-display mt-2 text-xl font-bold text-[var(--c-text)]">
                      {source} ↔ {target}
                    </h2>
                    <p className="mt-1 text-xs tabular-nums text-[var(--c-text-mute)]">
                      {activeEdge.chapters.length > 0
                        ? `互动章节：第 ${activeEdge.chapters.join("、")} 章`
                        : "来自人物设定关系"}
                    </p>
                  </div>

                  <div className="border-t border-[var(--c-border)] pt-3">
                    <div className="mb-2 text-xs font-semibold text-[var(--c-text-mute)]">关系阶段演进</div>
                    <div className="flex flex-wrap gap-1.5">
                      {stages.map((st, idx) => (
                        <span
                          key={`${st}-${idx}`}
                          className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-1 text-xs font-medium text-[var(--c-text)]"
                        >
                          {st}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="border-t border-[var(--c-border)] pt-3">
                    <div className="mb-2 text-xs font-semibold text-[var(--c-text-mute)]">原文支撑</div>
                    <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3 text-[12.5px] leading-relaxed text-[var(--c-text-soft)]">
                      {quote ? `“${quote}”` : "该关系边暂无单独摘录原句，可在完整案卷查看全部出场上下文。"}
                    </div>
                  </div>

                  <div className="mt-auto grid gap-2 pt-2">
                    <button
                      type="button"
                      onClick={() => setSelectedEdgeKey(null)}
                      className="inline-flex h-8 items-center justify-center rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] text-xs font-medium text-[var(--c-text)] transition hover:border-[var(--c-border-strong)]"
                    >
                      返回人物案卷
                    </button>
                  </div>
                </>
              )
            })()
          ) : selectedNode ? (
            <PersonFolioInspector
              novelId={novelId}
              selectedNode={selectedNode}
              selectedSummary={selectedSummary}
              selectedProfile={selectedProfile}
              profileLoading={profileLoading}
              chapterCap={chapterCap < analyzedRange[1] ? chapterCap : undefined}
              selectedNodeEdges={selectedNodeEdges}
              memberGroups={selectedMemberGroups}
              onSelectEdge={(s, t) => setSelectedEdgeKey(edgeKey(s, t))}
              onFocusPerson={focusAndCenterNode}
              onOpenEntityDrawer={(name, type, initialTab) => setDrawerTarget({ name, type, initialTab })}
              onNavigatePersonHub={(name) => navigate(`/persons/${novelId}?person=${encodeURIComponent(name)}`)}
            />
          ) : (
            <div className="flex h-full items-center justify-center text-xs text-[var(--c-text-mute)]">
              点击左侧节点或连线查看详查
            </div>
          )}
        </aside>
      </div>

      {/* 原地案卷侧滑抽屉（查看物品归并/时间线/一跳关系全貌无需跳走） */}
      {drawerTarget && novelId && (
        <EntityModal
          novelId={novelId}
          type={drawerTarget.type}
          name={drawerTarget.name}
          initialTab={drawerTarget.initialTab}
          onClose={() => setDrawerTarget(null)}
        />
      )}
    </div>
  )
}
