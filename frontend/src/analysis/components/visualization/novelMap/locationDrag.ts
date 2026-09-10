/**
 * 地点拖拽（编辑模式）：d3-drag 绑定 .location-item 分组，
 * 拖拽时 counter-scale 更新数据属性与图标/标签位置，松手回调画布坐标。
 * 无 React 依赖。
 */
import * as d3Drag from "d3-drag"
import * as d3Selection from "d3-selection"
import * as d3Zoom from "d3-zoom"
import type { MapLocation } from "@/api/types"
import { TIER_ICON_SIZE, TIER_TEXT_SIZE } from "./tiers"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface DragCtx {
  editMode: boolean
  locMap: Map<string, MapLocation>
  iconDefs: Map<string, string>
  transformRef: { current: d3Zoom.ZoomTransform }
  /** 拖拽结束：回传 (地点名, 画布 x, 画布 y) */
  onDragEnd?: (name: string, canvasX: number, canvasY: number) => void
}

export function setupLocationDrag(svg: SvgSel, ctx: DragCtx): void {
  const locationItems = svg.selectAll<SVGGElement, unknown>(".location-item")

  // Remove existing drag handlers first
  locationItems.on(".drag", null)

  // Only enable drag in edit mode
  if (!ctx.editMode) {
    locationItems.style("cursor", "pointer")
    return
  }

  let hasDragged = false

  const drag = d3Drag
    .drag<SVGGElement, unknown>()
    .clickDistance(5)
    .on("start", function (event: d3Drag.D3DragEvent<SVGGElement, unknown, unknown>) {
      // Prevent zoom during drag
      event.sourceEvent.stopPropagation()
      hasDragged = false
      d3Selection.select(this).raise().style("cursor", "grabbing")
    })
    .on("drag", function (event: d3Drag.D3DragEvent<SVGGElement, unknown, unknown>) {
      hasDragged = true
      const g = d3Selection.select(this)
      const name = g.attr("data-name")
      if (!name) return
      const tier = g.attr("data-tier") as string
      const iconSize = TIER_ICON_SIZE[tier] ?? 20
      const fontSize = TIER_TEXT_SIZE[tier] ?? 12
      const iconName = ctx.locMap.get(name)?.icon ?? "generic"

      // Convert screen dx/dy to canvas coords by dividing by current scale
      const t = ctx.transformRef.current
      const canvasX = (event.sourceEvent.offsetX - t.x) / t.k
      const canvasY = (event.sourceEvent.offsetY - t.y) / t.k

      // Update data attributes for counter-scale
      g.attr("data-x", canvasX).attr("data-y", canvasY)
      g.attr("transform",
        `translate(${canvasX},${canvasY}) scale(${1 / t.k}) translate(${-canvasX},${-canvasY})`)

      // 更新图标位置。两种主题的节点形态不同：
      //   太空主题 → <circle>，用 cx/cy 定位（半径即 nodeRadius，不需要 scale）
      //   普通主题 → <g>，用 transform 定位
      // 原实现只处理 <g>：太空主题下节点圆留在原处，且因为给 <circle> 加了
      // scale(iconSize/48) 还会连圆心一起缩放位移。光晕 <.loc-glow> 同样要跟着走。
      const iconNode = g.select(".loc-icon")
      if (!iconNode.empty()) {
        if ((iconNode.node() as Element | null)?.tagName.toLowerCase() === "circle") {
          iconNode.attr("cx", canvasX).attr("cy", canvasY)
          g.select(".loc-glow").attr("cx", canvasX).attr("cy", canvasY)
        } else if (ctx.iconDefs.has(iconName)) {
          iconNode.attr(
            "transform",
            `translate(${canvasX - iconSize / 2}, ${canvasY - iconSize / 2}) scale(${iconSize / 48})`,
          )
        }
      }

      // Update text position
      g.select(".loc-label")
        .attr("x", canvasX)
        .attr("y", canvasY + iconSize / 2 + fontSize * 0.9)

      // Update hit-area circle position
      g.select(".loc-hitarea")
        .attr("cx", canvasX)
        .attr("cy", canvasY)
    })
    .on("end", function (event: d3Drag.D3DragEvent<SVGGElement, unknown, unknown>) {
      d3Selection.select(this).style("cursor", "pointer")
      if (!hasDragged) return // Click, not drag — let the click handler fire

      const name = d3Selection.select(this).attr("data-name")
      if (!name) return

      const t = ctx.transformRef.current
      const canvasX = (event.sourceEvent.offsetX - t.x) / t.k
      const canvasY = (event.sourceEvent.offsetY - t.y) / t.k

      ctx.onDragEnd?.(name, canvasX, canvasY)
    })

  locationItems.call(drag)
}
