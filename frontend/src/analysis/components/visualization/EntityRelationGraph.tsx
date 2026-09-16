/**
 * 实体关系迷你图（弹窗内用）—— 以某个实体为中心的一跳邻居。
 *
 * 为什么用 react-force-graph-2d 而不是手绘 SVG：
 * 同一份关系数据在这个项目里此前有**三套渲染**——人物工作台（ForceGraph2D）、
 * 势力页（ForceGraph2D）、以及弹窗里那套固定径向的 SVG 圆环。圆环那套的问题是
 * 位置写死、点节点只能整图重画（没有"居中过去"的过程感），且节点一多就糊成一圈。
 * 这里改用与另两处同一个库：不新增依赖，行为一致，并自带 centerAt 平滑居中。
 *
 * 交互约定：
 * - 点邻居节点 → 先平滑把该节点移到画布中心（视觉确认"我点了谁"），再打开其档案；
 * - 图稳定后 zoomToFit 保证邻居都在视野内，随后把中心实体移回正中；
 * - 支持拖拽与滚轮缩放（库自带）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import ForceGraph2D, {
  type ForceGraphMethods,
  type LinkObject,
  type NodeObject,
} from "react-force-graph-2d"

export interface RelationNodeInput {
  name: string
  /** 关系类型文案，如「夫妻」「情敌」 */
  type: string
  /** 关系类别色（与全书关系图同一套 REL_LABEL 色板） */
  color: string
}

type GNode = {
  id: string
  color: string
  isCenter: boolean
}

type GLink = {
  color: string
}

const CENTER_COLOR = "#047857"

export function EntityRelationGraph({
  center,
  nodes,
  height = 320,
  onOpen,
}: {
  center: string
  nodes: RelationNodeInput[]
  height?: number
  onOpen: (name: string) => void
}) {
  const graphRef = useRef<ForceGraphMethods<NodeObject<GNode>, LinkObject<GNode, GLink>> | undefined>(undefined)
  const boxRef = useRef<HTMLDivElement | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  /**
   * ForceGraph2D 的 width/height 默认取 **window 尺寸**（不是父容器），
   * 不显式传就会渲染成整屏大小的 canvas —— 实测在弹窗里量到 1512x1000。
   * 这里用 ResizeObserver 跟随容器宽度。
   */
  const [boxW, setBoxW] = useState(0)

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    setBoxW(el.clientWidth)
    if (typeof ResizeObserver === "undefined") return
    const ro = new ResizeObserver(() => setBoxW(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const graphData = useMemo(
    () => ({
      nodes: [
        { id: center, color: CENTER_COLOR, isCenter: true },
        ...nodes
          .filter((n) => n.name && n.name !== center)
          .map((n) => ({ id: n.name, color: n.color, isCenter: false })),
      ],
      links: nodes
        .filter((n) => n.name && n.name !== center)
        .map((n) => ({ source: center, target: n.name, color: n.color })),
    }),
    [center, nodes],
  )

  // 力参数：默认的 charge 对这种「一个中心 + 一圈邻居」太挤，拉开一点
  useEffect(() => {
    const fg = graphRef.current
    if (!fg) return
    fg.d3Force("charge")?.strength(-160)
    fg.d3Force("link")?.distance(78)
  }, [graphData])

  useEffect(() => () => { if (timerRef.current) clearTimeout(timerRef.current) }, [])

  /** 图稳定：先 fit 保证邻居可见，再把中心实体移回正中（用户要的"居中"）。 */
  const settle = useCallback(() => {
    const fg = graphRef.current
    if (!fg) return
    fg.zoomToFit(280, 48)
    const c = graphData.nodes.find((n) => n.isCenter)
    const cx = (c as unknown as { x?: number })?.x
    const cy = (c as unknown as { y?: number })?.y
    if (cx != null && cy != null) fg.centerAt(cx, cy, 280)
  }, [graphData])

  const clickNode = useCallback(
    (node: NodeObject<GNode>) => {
      if (node.isCenter) return
      // 先把被点的节点平滑移到中心（有"居中过去"的过程感），再切档案。
      // 立刻切会让本次动画失去意义 —— 图会整个重排。
      const fg = graphRef.current
      const { x, y } = node
      if (fg && x != null && y != null) fg.centerAt(x, y, 340)
      if (timerRef.current) clearTimeout(timerRef.current)
      timerRef.current = setTimeout(() => onOpen(node.id), 360)
    },
    [onOpen],
  )

  const paintNode = useCallback(
    (node: NodeObject<GNode>, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const { x, y } = node
      if (x == null || y == null) return
      const isCenter = !!node.isCenter
      const r = isCenter ? 15 : 6

      ctx.beginPath()
      ctx.arc(x, y, r, 0, 2 * Math.PI)
      ctx.fillStyle = isCenter ? CENTER_COLOR : "#fdfcf7"
      ctx.fill()
      ctx.strokeStyle = isCenter ? "#047857" : node.color
      ctx.lineWidth = (isCenter ? 2 : 1.6) / globalScale
      ctx.stroke()

      const fontSize = Math.max(11.5 / globalScale, 2.5)
      ctx.font = `${isCenter ? 700 : 500} ${fontSize}px PingFang SC, sans-serif`
      ctx.textAlign = "center"
      ctx.textBaseline = "top"
      if (isCenter) {
        ctx.fillStyle = "#ffffff"
        ctx.textBaseline = "middle"
        ctx.fillText(node.id, x, y)
      } else {
        ctx.fillStyle = "#3d382e"
        ctx.fillText(node.id, x, y + r + 3 / globalScale)
      }
    },
    [],
  )

  if (nodes.length === 0) {
    return <p className="pm-empty">暂无关系数据</p>
  }

  return (
    <div className="pm-graph" ref={boxRef} style={{ height, width: "100%" }}>
      <ForceGraph2D
        ref={graphRef}
        graphData={graphData}
        width={boxW || undefined}
        height={height}
        backgroundColor="rgba(0,0,0,0)"
        nodeRelSize={4}
        nodeCanvasObject={paintNode}
        nodePointerAreaPaint={(node, color, ctx) => {
          const { x, y } = node
          if (x == null || y == null) return
          ctx.beginPath()
          ctx.arc(x, y, node.isCenter ? 16 : 14, 0, 2 * Math.PI)
          ctx.fillStyle = color
          ctx.fill()
        }}
        linkColor={(l: LinkObject<GNode, GLink>) => l.color ?? "var(--c-border)"}
        linkWidth={1.3}
        linkDirectionalParticles={0}
        onNodeClick={clickNode}
        onEngineStop={settle}
        cooldownTime={2200}
        warmupTicks={30}
        enableNodeDrag
        minZoom={0.4}
        maxZoom={5}
      />
    </div>
  )
}

export default EntityRelationGraph
