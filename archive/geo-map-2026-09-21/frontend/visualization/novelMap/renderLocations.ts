/**
 * 地点图标与标签渲染：按层级分组、counter-scale、三态着色（当前/可见/已揭示）、
 * 点击/双击回调与折叠徽章。无 React 依赖。
 */
import * as d3Selection from "d3-selection"
import type { MapLayoutItem, MapLocation } from "@/api/types"
import { SPACE_THEME, getSpaceGlowRadius, getSpaceNodeColor } from "@/lib/mapRenderer/spaceTheme"
import { TIER_FONT_WEIGHT, TIER_ICON_SIZE, TIER_TEXT_SIZE, TIERS } from "./tiers"
import { locationColor } from "./style"

export type SvgSel = d3Selection.Selection<SVGSVGElement, unknown, null, undefined>

export interface LocationsCtx {
  darkBg: boolean
  spaceThemeProp: boolean
  layoutMode: string
  iconDefs: Map<string, string>
  locMap: Map<string, MapLocation>
  layout: MapLayoutItem[]
  visibleLocationNames: Set<string>
  revealedLocationNames?: Set<string>
  currentLocation?: string | null
  collapsedChildCount?: Map<string, number>
  /** 单击 → 实体卡片；缺省则无点击行为 */
  onClick?: (name: string) => void
  /** 双击 → 展开/收起子地点；缺省则无双击行为 */
  onToggleExpand?: (name: string) => void
}

export function renderLocations(svg: SvgSel, ctx: LocationsCtx): void {
  const {
    darkBg, spaceThemeProp, layoutMode, iconDefs, locMap, layout,
    visibleLocationNames, currentLocation, collapsedChildCount,
  } = ctx
  const revealed = ctx.revealedLocationNames ?? new Set<string>()
  const locationItems = layout.filter((item) => !item.is_portal)

  // Clear all tier groups
  for (const tier of TIERS) {
    svg.select(`#locations-${tier}`).selectAll("*").remove()
  }

  for (const item of locationItems) {
    const loc = locMap.get(item.name)
    const tier = (loc?.tier ?? "city") as typeof TIERS[number]
    const tierG = svg.select(`#locations-${tier}`)
    if (tierG.empty()) continue

    const isActive = visibleLocationNames.has(item.name)
    const isRevealed = !isActive && revealed.has(item.name)
    const isCurrent = currentLocation === item.name
    const mention = loc?.mention_count ?? 0
    const locRole = loc?.role

    let color: string
    let opacity: number
    if (isCurrent) {
      color = "#f59e0b"
      opacity = 1
    } else if (isActive) {
      color = locationColor(loc?.type ?? "", item.name)
      opacity = 1
    } else if (isRevealed) {
      color = "#9ca3af"
      opacity = 0.35
    } else {
      color = locationColor(loc?.type ?? "", item.name)
      opacity = 0.2
    }

    // Role-based adjustments for active locations
    let iconScale = 1.0
    let strokeDasharray: string | null = null
    if (isActive && locRole === "referenced") {
      opacity *= 0.5
      iconScale = 0.7
    } else if (isActive && locRole === "boundary") {
      opacity *= 0.6
      strokeDasharray = "3 2"
    }

    // Confidence-based styling: unconstrained locations get dashed ring (constraint mode only)
    const isUnconstrained = layoutMode === "constraint" && isActive && loc?.placement_confidence === "unconstrained"
    if (isUnconstrained && !strokeDasharray) {
      strokeDasharray = "4 3"
      opacity *= 0.85
    }

    const iconName = loc?.icon ?? "generic"
    const baseIconSize = TIER_ICON_SIZE[tier] ?? 20
    const iconSize = baseIconSize * iconScale

    // Location group — counter-scaled at position
    // The group translates to the location point; icon/label use local coords
    const locG = tierG
      .append("g")
      .attr("class", "location-item")
      .attr("data-name", item.name)
      .attr("data-tier", tier)
      .attr("data-x", item.x)
      .attr("data-y", item.y)
      .style("cursor", "pointer")

    // Transparent hit-area circle for reliable click/hover detection
    const hitCircle = locG
      .append("circle")
      .attr("class", "loc-hitarea")
      .attr("cx", item.x)
      .attr("cy", item.y)
      .attr("r", Math.max(iconSize / 2 + 6, 14))
      .attr("fill", "transparent")

    // Tooltip for unconstrained (speculative) placements
    if (isUnconstrained) {
      hitCircle.append("title").text("推测放置（无空间约束）")
    }

    // Icon — render as inner SVG group (local coords centered at origin)
    if (spaceThemeProp) {
      // Space theme: glowing circle node
      const spaceColor = getSpaceNodeColor(tier)
      const glowR = getSpaceGlowRadius(tier)
      const nodeRadius = iconSize / 2
      if (glowR > 0) {
        locG
          .append("circle")
          .attr("class", "loc-glow")
          .attr("cx", item.x)
          .attr("cy", item.y)
          .attr("r", nodeRadius + glowR)
          .attr("fill", spaceColor)
          .attr("opacity", opacity * 0.15)
          .style("pointer-events", "none")
          .style("filter", `blur(${glowR * 0.6}px)`)
      }
      locG
        .append("circle")
        .attr("class", "loc-icon")
        .attr("cx", item.x)
        .attr("cy", item.y)
        .attr("r", nodeRadius)
        .attr("fill", spaceColor)
        .attr("opacity", opacity)
        .attr("stroke", "rgba(255,255,255,0.3)")
        .attr("stroke-width", 0.5)
    } else {
      const iconContent = iconDefs.get(iconName)
      if (iconContent) {
        const iconG = locG
          .append("g")
          .attr("class", "loc-icon")
          .attr(
            "transform",
            `translate(${item.x - iconSize / 2}, ${item.y - iconSize / 2}) scale(${iconSize / 48})`,
          )
          .attr("fill", color)
          .attr("opacity", opacity)
        iconG.html(iconContent)
      }
    }

    // Lock indicator for locked locations
    if (loc?.locked) {
      locG
        .append("text")
        .attr("x", item.x + iconSize / 2 + 2)
        .attr("y", item.y - iconSize / 2)
        .attr("font-size", "10px")
        .attr("fill", darkBg ? "#fbbf24" : "#b45309")
        .attr("opacity", opacity)
        .style("pointer-events", "none")
        .text("\uD83D\uDD12")  // lock emoji
    }

    // Dashed border ring (boundary-role or unconstrained confidence)
    if (strokeDasharray && isActive) {
      locG
        .append("circle")
        .attr("cx", item.x)
        .attr("cy", item.y)
        .attr("r", iconSize / 2 + 3)
        .attr("fill", "none")
        .attr("stroke", color)
        .attr("stroke-width", 1)
        .attr("stroke-dasharray", strokeDasharray)
        .attr("opacity", opacity)
    }

    // Label (hidden by default — collision detection will show visible ones)
    const textColor = spaceThemeProp
      ? SPACE_THEME.labelColor
      : isRevealed
        ? "#9ca3af"
        : mention >= 3
          ? darkBg ? "#e5e7eb" : "#374151"
          : "#9ca3af"
    const fontSize = TIER_TEXT_SIZE[tier] ?? 12

    const labelEl = locG
      .append("text")
      .attr("class", "loc-label")
      .attr("x", item.x)
      .attr("y", item.y + iconSize / 2 + fontSize * 0.9)
      .attr("text-anchor", "middle")
      .attr("font-size", `${fontSize}px`)
      .attr("font-weight", TIER_FONT_WEIGHT[tier] ?? 400)
      .attr("fill", textColor)
      .attr("opacity", opacity)
      .attr("stroke", darkBg ? "rgba(0,0,0,0.6)" : "#ffffff")
      .attr("stroke-width", (TIER_FONT_WEIGHT[tier] ?? 400) >= 600 ? 2.5 : 1.5)
      .attr("paint-order", "stroke")
      .style("pointer-events", "none")
      .text(item.name)
    if (spaceThemeProp) {
      labelEl.style("filter", `drop-shadow(0 0 3px ${SPACE_THEME.labelGlow})`)
    }

    // Click handler (single-click → entity card)
    locG.on("click", (event: MouseEvent) => {
      event.stopPropagation()
      ctx.onClick?.(item.name)
    })

    // Double-click → toggle expand/collapse children
    locG.on("dblclick", (event: MouseEvent) => {
      event.stopPropagation()
      event.preventDefault()
      ctx.onToggleExpand?.(item.name)
    })

    // Collapsed-children badge ("+N")
    const childN = collapsedChildCount?.get(item.name)
    if (childN && childN > 0) {
      const badgeR = 7
      const bx = item.x + iconSize / 2 + 2
      const by = item.y - iconSize / 2 - 2
      locG
        .append("circle")
        .attr("class", "collapse-badge")
        .attr("cx", bx)
        .attr("cy", by)
        .attr("r", badgeR)
        .attr("fill", "#3b82f6")
        .attr("stroke", darkBg ? "#1e293b" : "#ffffff")
        .attr("stroke-width", 1.5)
        .style("cursor", "pointer")
      locG
        .append("text")
        .attr("class", "collapse-badge-text")
        .attr("x", bx)
        .attr("y", by + 3.5)
        .attr("text-anchor", "middle")
        .attr("font-size", "8px")
        .attr("font-weight", 700)
        .attr("fill", "#ffffff")
        .style("pointer-events", "none")
        .text(`+${childN}`)
    }
  }
}
