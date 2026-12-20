/**
 * 实体关系一跳迷你图（侧栏 / 弹窗内用）。
 *
 * 修复与升级要点：
 * 1. 容器测量：等待 boxW > 0 后再挂载 ForceGraph2D（避免 width={undefined} 回退到 1500px 整屏宽导致右裁切）；
 * 2. 暖纸主题：遵循全站 --c-* 变量体系，中心节点为木棕 #8a5a32，告别冷绿 #047857；
 * 3. 连线可读性：连线中点带小型关系标签（如「夫妻」「父子」），并在碰撞/边界范围内自适应 zoomToFit 居中。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import ForceGraph2D, {
  type ForceGraphMethods,
  type LinkObject,
  type NodeObject,
} from "react-force-graph-2d"

export interface RelationNodeInput {
  name: string
  /** 关系类型文案（应传入当前最新阶段，如「夫妻」「父子」） */
  type: string
  /** 关系类别色 */
  color: string
}

type GNode = {
  id: string
  color: string
  isCenter: boolean
  relType: string
}

type GLink = {
  color: string
  label: string
}

interface CanvasTheme {
  surface: string
  brand: string
  brandOn: string
  text: string
  border: string
  halo: string
}

function resolveCanvasColor(raw: string | undefined, style: CSSStyleDeclaration | null, fallback: string): string {
  const trimmed = (raw || "").trim()
  if (!trimmed) return fallback
  const varMatch = /^var\(\s*(--[\w-]+)(?:\s*,\s*([^)]+))?\s*\)$/.exec(trimmed)
  if (!varMatch) return trimmed
  const resolved = style?.getPropertyValue(varMatch[1]).trim()
  return resolved || (varMatch[2] || "").trim() || fallback
}

function readGraphTheme(): CanvasTheme {
  if (typeof window === "undefined" || !document?.documentElement) {
    return {
      surface: "#fdfcf7",
      brand: "#8a5a32",
      brandOn: "#fdfcf7",
      text: "#23211d",
      border: "#e6dfcf",
      halo: "rgba(138, 90, 50, 0.14)",
    }
  }
  const s = getComputedStyle(document.documentElement)
  const v = (k: string, f: string) => s.getPropertyValue(k).trim() || f
  return {
    surface: v("--c-surface", "#fdfcf7"),
    brand: v("--c-brand", "#8a5a32"),
    brandOn: v("--c-brand-on", "#fdfcf7"),
    text: v("--c-text", "#23211d"),
    border: v("--c-border", "#e6dfcf"),
    halo: v("--viz-halo", "rgba(138, 90, 50, 0.14)"),
  }
}

export function EntityRelationGraph({
  center,
  nodes,
  height = 300,
  onOpen,
}: {
  center: string
  nodes: RelationNodeInput[]
  height?: number
  onOpen: (name: string) => void
}) {
  const graphRef = useRef<ForceGraphMethods<NodeObject<GNode>, LinkObject<GNode, GLink>> | undefined>(undefined)
  const boxRef = useRef<HTMLDivElement | null>(null)
  const [boxW, setBoxW] = useState(0)
  const [hoverId, setHoverId] = useState<string | null>(null)
  const [skinTick, setSkinTick] = useState(0)

  useEffect(() => {
    if (typeof MutationObserver === "undefined" || !document?.documentElement) return
    const obs = new MutationObserver(() => setSkinTick((n) => n + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-skin"] })
    return () => obs.disconnect()
  }, [])

  const theme = useMemo(() => {
    void skinTick
    return readGraphTheme()
  }, [center, skinTick])

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => {
      const next = Math.floor(el.getBoundingClientRect().width || el.clientWidth)
      if (next > 0) setBoxW((prev) => (prev === next ? prev : next))
    }
    measure()
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure)
      return () => window.removeEventListener("resize", measure)
    }
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // 控制一跳图邻居上限为 14 以内（超出可在「在全书关系图定位」查看），保持可读构图
  const cappedNodes = useMemo(() => {
    const seen = new Set<string>([center])
    const list: RelationNodeInput[] = []
    for (const n of nodes) {
      if (!n.name || seen.has(n.name)) continue
      seen.add(n.name)
      list.push(n)
      if (list.length >= 16) break
    }
    return list
  }, [center, nodes])

  const graphData = useMemo(() => {
    void skinTick
    const style = typeof window !== "undefined" && document?.documentElement
      ? getComputedStyle(document.documentElement)
      : null
    const count = Math.max(1, cappedNodes.length)
    const radius = count <= 5 ? 64 : count <= 10 ? 78 : 88
    return {
      nodes: [
        { id: center, color: theme.brand, isCenter: true, relType: "", fx: 0, fy: 0 },
        ...cappedNodes.map((n, idx) => {
          const angle = -Math.PI / 2 + (idx * 2 * Math.PI) / count
          const resolvedColor = resolveCanvasColor(n.color, style, theme.border)
          return {
            id: n.name,
            color: resolvedColor,
            isCenter: false,
            relType: n.type,
            x: Math.cos(angle) * radius,
            y: Math.sin(angle) * radius,
          }
        }),
      ],
      links: cappedNodes.map((n) => ({
        source: center,
        target: n.name,
        color: resolveCanvasColor(n.color, style, theme.border),
        label: n.type || "",
      })),
    }
  }, [center, cappedNodes, theme.brand, theme.border, skinTick])

  const settle = useCallback(() => {
    if (!boxW) return
    graphRef.current?.zoomToFit(240, 42)
  }, [boxW])

  useEffect(() => {
    const fg = graphRef.current
    if (!fg || !boxW) return
    fg.d3Force("charge")?.strength(cappedNodes.length > 8 ? -210 : -170)
    fg.d3Force("link")?.distance(cappedNodes.length > 8 ? 88 : 74)
    const timer = window.setTimeout(() => settle(), 120)
    return () => window.clearTimeout(timer)
  }, [graphData, boxW, cappedNodes.length, settle])

  const clickNode = useCallback(
    (node: NodeObject<GNode>) => {
      if (node.isCenter) return
      onOpen(node.id)
    },
    [onOpen],
  )

  const paintLink = useCallback(
    (link: LinkObject<GNode, GLink>, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const s = typeof link.source === "object" ? (link.source as NodeObject<GNode>) : null
      const t = typeof link.target === "object" ? (link.target as NodeObject<GNode>) : null
      if (!s || !t || s.x == null || s.y == null || t.x == null || t.y == null) return
      const isHot = hoverId ? t.id === hoverId || s.id === hoverId : false
      const color = link.color || theme.border

      ctx.save()
      ctx.globalAlpha = hoverId ? (isHot ? 0.95 : 0.35) : 0.72
      ctx.beginPath()
      ctx.moveTo(s.x, s.y)
      ctx.lineTo(t.x, t.y)
      ctx.strokeStyle = color
      ctx.lineWidth = (isHot ? 2 : 1.35) / globalScale
      ctx.stroke()

      // 悬停或节点较少（<=8）时显示边上关系标签，避免 14 个标签挤作一团
      if (link.label && (isHot || cappedNodes.length <= 8)) {
        const mx = s.x + (t.x - s.x) * 0.46
        const my = s.y + (t.y - s.y) * 0.46
        const fs = Math.max(9.5 / globalScale, 2.5)
        ctx.font = `600 ${fs}px PingFang SC, sans-serif`
        const w = ctx.measureText(link.label).width
        const px = 3.5 / globalScale
        const py = 1.6 / globalScale
        ctx.globalAlpha = hoverId && !isHot ? 0.45 : 0.96
        ctx.fillStyle = theme.surface
        ctx.strokeStyle = color
        ctx.lineWidth = 0.85 / globalScale
        ctx.beginPath()
        if (typeof ctx.roundRect === "function") {
          ctx.roundRect(mx - w / 2 - px, my - fs / 2 - py, w + px * 2, fs + py * 2, 3 / globalScale)
        } else {
          ctx.rect(mx - w / 2 - px, my - fs / 2 - py, w + px * 2, fs + py * 2)
        }
        ctx.fill()
        ctx.stroke()
        ctx.textAlign = "center"
        ctx.textBaseline = "middle"
        ctx.fillStyle = isHot ? color : theme.text
        ctx.fillText(link.label.slice(0, 6), mx, my)
      }
      ctx.restore()
    },
    [hoverId, theme, cappedNodes.length],
  )

  const paintNode = useCallback(
    (node: NodeObject<GNode>, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const { x, y } = node
      if (x == null || y == null) return
      const isCenter = !!node.isCenter
      const isHot = hoverId === node.id
      const r = isCenter ? 16 : isHot ? 8.5 : 7

      ctx.save()
      if (!isCenter && hoverId && !isHot) {
        ctx.globalAlpha = 0.48
      }
      if (isCenter) {
        ctx.beginPath()
        ctx.arc(x, y, r + 4 / globalScale, 0, 2 * Math.PI)
        ctx.fillStyle = theme.halo
        ctx.fill()
      }

      ctx.beginPath()
      ctx.arc(x, y, r, 0, 2 * Math.PI)
      ctx.fillStyle = isCenter ? theme.brand : theme.surface
      ctx.fill()
      ctx.strokeStyle = isCenter ? theme.brand : node.color
      ctx.lineWidth = (isCenter ? 2 : 1.7) / globalScale
      ctx.stroke()

      const fontSize = Math.max(11 / globalScale, 2.8)
      ctx.font = `${isCenter ? 700 : 600} ${fontSize}px PingFang SC, sans-serif`
      ctx.textAlign = "center"
      if (isCenter) {
        ctx.fillStyle = theme.brandOn
        ctx.textBaseline = "middle"
        ctx.fillText(node.id.slice(0, 4), x, y)
      } else {
        const w = ctx.measureText(node.id).width
        const ly = y + r + 3.5 / globalScale
        ctx.save()
        ctx.globalAlpha = hoverId && !isHot ? 0.42 : 0.88
        ctx.fillStyle = theme.surface
        ctx.fillRect(x - w / 2 - 2 / globalScale, ly - 1 / globalScale, w + 4 / globalScale, fontSize + 2 / globalScale)
        ctx.restore()
        ctx.fillStyle = theme.text
        ctx.textBaseline = "top"
        ctx.fillText(node.id, x, ly)
      }
      ctx.restore()
    },
    [hoverId, theme],
  )

  if (nodes.length === 0) {
    return <p className="pm-empty">暂无关系数据</p>
  }

  return (
    <div className="pm-graph" ref={boxRef} style={{ height, width: "100%", overflow: "hidden" }}>
      {boxW > 0 && (
        <ForceGraph2D
          ref={graphRef}
          graphData={graphData}
          width={boxW}
          height={height}
          backgroundColor="rgba(0,0,0,0)"
          nodeRelSize={4}
          nodeCanvasObject={paintNode}
          nodePointerAreaPaint={(node, color, ctx) => {
            const { x, y } = node
            if (x == null || y == null) return
            ctx.beginPath()
            ctx.arc(x, y, node.isCenter ? 17 : 14, 0, 2 * Math.PI)
            ctx.fillStyle = color
            ctx.fill()
          }}
          linkCanvasObject={paintLink}
          linkColor={() => "rgba(0,0,0,0)"}
          linkWidth={2}
          linkDirectionalParticles={0}
          onNodeClick={clickNode}
          onNodeHover={(node) => setHoverId(node ? (node as GNode).id : null)}
          onEngineStop={settle}
          cooldownTime={1400}
          warmupTicks={35}
          enableNodeDrag
          minZoom={0.4}
          maxZoom={5}
        />
      )}
    </div>
  )
}

export default EntityRelationGraph
