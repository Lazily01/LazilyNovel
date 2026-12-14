import type { GraphEdge, GraphNode } from "./graphTypes"

export interface OrgNodeInput {
  id: string
  name: string
  type: string
  member_count: number
}

export interface OrgMemberInput {
  person: string
  role: string
  status: string
}

export interface OrgRelationInput {
  source: string | OrgNodeInput
  target: string | OrgNodeInput
  type: string
  chapter: number
}

export interface FactionGroup {
  id: string
  type: string
  memberCount: number
  isDerived?: boolean
  color: string
  members: { name: string; role: string }[]
}

export interface FactionBridge {
  id: string
  from: string
  to: string
  label: string
  bridgePeople: string[]
  chapters: number[]
}

const CLUSTER_COLORS = [
  "#b47840",
  "#4c8b68",
  "#c46363",
  "#ba8745",
  "#5a8d9b",
  "#8c749c",
  "#6e8c5d",
]

function edgeEndIds(edge: GraphEdge): { source: string; target: string } {
  return {
    source: typeof edge.source === "string" ? edge.source : edge.source.id,
    target: typeof edge.target === "string" ? edge.target : edge.target.id,
  }
}

/**
 * 将后端 /factions 数据拆分为「有效组织」、「无成员空场所噪点」，
 * 并从亲属强连通分量中补出家庭核心群（如《许三观卖血记》中的许三观一家、何小勇家），
 * 同时自动推导缺失的跨阵营人员桥梁与互动联系。
 */
export function buildFactionTopology(
  orgs: OrgNodeInput[],
  orgMembers: Record<string, OrgMemberInput[]>,
  orgRelations: OrgRelationInput[],
  nodes: GraphNode[],
  edges: GraphEdge[],
): {
  populatedGroups: FactionGroup[]
  archivedOrgs: OrgNodeInput[]
  bridges: FactionBridge[]
  nodePrimaryCluster: Map<string, { id: string; label: string; color: string }>
} {
  const populatedGroups: FactionGroup[] = []
  const archivedOrgs: OrgNodeInput[] = []
  const orgPeopleSet = new Set<string>()
  let colorIdx = 0

  for (const org of orgs) {
    const rawMembers = orgMembers[org.name] ?? []
    const members = rawMembers.map((m) => ({ name: m.person, role: m.role || "" }))
    if (members.length > 0 || org.member_count > 0) {
      const color = CLUSTER_COLORS[colorIdx % CLUSTER_COLORS.length]
      colorIdx += 1
      populatedGroups.push({
        id: org.name,
        type: org.type || "组织",
        memberCount: Math.max(org.member_count, members.length),
        color,
        members,
      })
      for (const m of members) orgPeopleSet.add(m.name)
    } else {
      archivedOrgs.push(org)
    }
  }

  // 若图节点仅自带 node.org 而无 /factions 记录，同步补充归属势力
  if (orgs.length === 0) {
    const byOrg = new Map<string, string[]>()
    for (const n of nodes) {
      const orgName = (n.org || "").trim()
      if (!orgName) continue
      const list = byOrg.get(orgName) ?? []
      list.push(n.id)
      byOrg.set(orgName, list)
    }
    for (const [orgId, names] of byOrg.entries()) {
      const color = CLUSTER_COLORS[colorIdx % CLUSTER_COLORS.length]
      colorIdx += 1
      populatedGroups.push({
        id: orgId,
        type: "归属势力",
        memberCount: names.length,
        color,
        members: names.map((name) => ({ name, role: "" })),
      })
      for (const nm of names) orgPeopleSet.add(nm)
    }
  }

  // 从 family 连线提取规模 >= 3 的核心家庭/宗族圈（避免所有生活流小说势力页空荡）
  const familyAdj = new Map<string, Set<string>>()
  const edgePairLookup = new Map<string, GraphEdge>()
  for (const e of edges) {
    const { source, target } = edgeEndIds(e)
    const k = source < target ? `${source}|${target}` : `${target}|${source}`
    edgePairLookup.set(k, e)
    if (e.category === "family") {
      if (!familyAdj.has(source)) familyAdj.set(source, new Set())
      if (!familyAdj.has(target)) familyAdj.set(target, new Set())
      familyAdj.get(source)!.add(target)
      familyAdj.get(target)!.add(source)
    }
  }

  const nodeAppearance = new Map(nodes.map((n) => [n.id, n.chapter_count || 0]))
  const visited = new Set<string>()
  const existingGroupIds = new Set(populatedGroups.map((g) => g.id))

  for (const seed of familyAdj.keys()) {
    if (visited.has(seed)) continue
    const comp: string[] = []
    const queue = [seed]
    visited.add(seed)
    while (queue.length > 0) {
      const cur = queue.shift()!
      comp.push(cur)
      for (const nxt of familyAdj.get(cur) ?? []) {
        if (!visited.has(nxt)) {
          visited.add(nxt)
          queue.push(nxt)
        }
      }
    }
    if (comp.length < 3) continue
    comp.sort((a, b) => (nodeAppearance.get(b) ?? 0) - (nodeAppearance.get(a) ?? 0))
    const anchor = comp[0]
    const familyLabel = `${anchor}一家`
    if (existingGroupIds.has(familyLabel)) continue
    existingGroupIds.add(familyLabel)
    const color = CLUSTER_COLORS[colorIdx % CLUSTER_COLORS.length]
    colorIdx += 1
    populatedGroups.push({
      id: familyLabel,
      type: "家庭/宗族",
      memberCount: comp.length,
      isDerived: true,
      color,
      members: comp.map((nm, idx) => ({ name: nm, role: idx === 0 ? "核心" : "亲属" })),
    })
  }

  // 主分组归属（图画布软聚簇着色用，家庭圈优先于零散机构，机构人数越多权重越稳）
  const nodePrimaryCluster = new Map<string, { id: string; label: string; color: string }>()
  for (const g of populatedGroups) {
    if (g.members.length < 2) continue
    for (const m of g.members) {
      const prev = nodePrimaryCluster.get(m.name)
      if (!prev || g.isDerived) {
        nodePrimaryCluster.set(m.name, { id: g.id, label: `${g.id} · ${g.members.length}人`, color: g.color })
      }
    }
  }

  // 按成员规模降序、显式组织在同规模下优先，确保核心阵营与大家族留在前列，不被 1 人小单位挤掉
  populatedGroups.sort((a, b) => {
    if (b.memberCount !== a.memberCount) return b.memberCount - a.memberCount
    return Number(Boolean(a.isDerived)) - Number(Boolean(b.isDerived))
  })

  // 合并显式阵营关系与自动推导的跨阵营人物桥接
  const bridgeMap = new Map<string, FactionBridge>()
  for (const r of orgRelations) {
    const s = typeof r.source === "string" ? r.source : r.source.name
    const t = typeof r.target === "string" ? r.target : r.target.name
    if (!s || !t || s === t) continue
    const k = s < t ? `${s}|${t}` : `${t}|${s}`
    const prev = bridgeMap.get(k)
    if (!prev) {
      bridgeMap.set(k, {
        id: k,
        from: s,
        to: t,
        label: r.type || "组织往来",
        bridgePeople: [],
        chapters: r.chapter > 0 ? [r.chapter] : [],
      })
    } else if (r.chapter > 0 && !prev.chapters.includes(r.chapter)) {
      prev.chapters.push(r.chapter)
    }
  }

  // 按跨组共享成员生成桥梁（如许三观同时在「许三观一家」和「丝厂」）
  const topGroups = populatedGroups.slice(0, 8)
  for (let i = 0; i < topGroups.length; i++) {
    for (let j = i + 1; j < topGroups.length; j++) {
      const ga = topGroups[i]
      const gb = topGroups[j]
      const setA = new Set(ga.members.map((m) => m.name))
      const shared = gb.members.map((m) => m.name).filter((nm) => setA.has(nm))
      const k = ga.id < gb.id ? `${ga.id}|${gb.id}` : `${gb.id}|${ga.id}`
      if (shared.length > 0) {
        const prev = bridgeMap.get(k)
        if (!prev) {
          bridgeMap.set(k, {
            id: k,
            from: ga.id,
            to: gb.id,
            label: `${shared[0]}等兼属`,
            bridgePeople: shared,
            chapters: [],
          })
        } else {
          for (const p of shared) {
            if (!prev.bridgePeople.includes(p)) prev.bridgePeople.push(p)
          }
        }
        continue
      }
      // 无共享成员时检查组间强关系边（例如：许玉兰 ↔ 何小勇 串联起两家）
      for (const ma of ga.members) {
        for (const mb of gb.members) {
          const pk = ma.name < mb.name ? `${ma.name}|${mb.name}` : `${mb.name}|${ma.name}`
          const edge = edgePairLookup.get(pk)
          if (!edge) continue
          const prev = bridgeMap.get(k)
          const personTag = `${ma.name}↔${mb.name}`
          if (!prev) {
            bridgeMap.set(k, {
              id: k,
              from: ga.id,
              to: gb.id,
              label: `${edge.relation_type || "往来"} (${personTag})`,
              bridgePeople: [ma.name, mb.name],
              chapters: [...(edge.chapters ?? [])],
            })
          } else {
            if (!prev.bridgePeople.includes(ma.name)) prev.bridgePeople.push(ma.name)
            if (!prev.bridgePeople.includes(mb.name)) prev.bridgePeople.push(mb.name)
          }
        }
      }
    }
  }

  return {
    populatedGroups,
    archivedOrgs,
    bridges: Array.from(bridgeMap.values()),
    nodePrimaryCluster,
  }
}

/**
 * 简单凸包（Monotone Chain）+ 外扩内边距，用于在 ForceGraph 画布底绘制柔和的阵营聚簇域。
 */
export function computePaddedHull(
  points: { x: number; y: number }[],
  padding = 28,
): { x: number; y: number }[] {
  if (points.length === 0) return []
  const cx = points.reduce((s, p) => s + p.x, 0) / points.length
  const cy = points.reduce((s, p) => s + p.y, 0) / points.length

  if (points.length <= 2) {
    // 2 个节点构造稳妥椭圆轮廓多边形（12边形），避免零面积退化
    const p0 = points[0]
    const p1 = points[points.length - 1]
    const dx = p1.x - p0.x
    const dy = p1.y - p0.y
    const dist = Math.hypot(dx, dy)
    const rx = dist / 2 + padding
    const ry = Math.max(padding * 0.95, 24)
    const angle = Math.atan2(dy, dx)
    const res: { x: number; y: number }[] = []
    for (let i = 0; i < 12; i++) {
      const th = (i / 12) * Math.PI * 2
      const lx = Math.cos(th) * rx
      const ly = Math.sin(th) * ry
      res.push({
        x: cx + lx * Math.cos(angle) - ly * Math.sin(angle),
        y: cy + lx * Math.sin(angle) + ly * Math.cos(angle),
      })
    }
    return res
  }

  const pts = [...points].sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x))
  const cross = (o: { x: number; y: number }, a: { x: number; y: number }, b: { x: number; y: number }) =>
    (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x)

  const lower: { x: number; y: number }[] = []
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.pop()
    }
    lower.push(p)
  }
  const upper: { x: number; y: number }[] = []
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i]
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.pop()
    }
    upper.push(p)
  }
  const hull = [...lower.slice(0, -1), ...upper.slice(0, -1)]
  return hull.map((p) => {
    const dx = p.x - cx
    const dy = p.y - cy
    const d = Math.hypot(dx, dy) || 1
    return {
      x: p.x + (dx / d) * padding,
      y: p.y + (dy / d) * padding,
    }
  })
}
