import { useMemo, useState } from "react"
import { ChevronDown, ChevronRight, GitBranch, Shield, Users } from "lucide-react"
import type { FactionBridge, FactionGroup, OrgNodeInput } from "@/lib/factionTopology"
import { cn } from "@/lib/utils"

interface Props {
  populatedGroups: FactionGroup[]
  archivedOrgs: OrgNodeInput[]
  bridges: FactionBridge[]
  selectedOrg: string | null
  selectedPersonId: string | null
  onSelectOrg: (orgId: string | null) => void
  onFocusPerson: (personName: string) => void
}

/**
 * 方向 A · 「势力与单位」交互拓扑与分组面板。
 * - 上方绘制「真实组织 + 家庭核心 + 跨组桥梁」可读拓扑 SVG；
 * - 主体只铺排有效组织与家庭群体，并将零成员场所/习俗收敛至可展开归档抽屉。
 */
export function FactionsOverviewPanel({
  populatedGroups,
  archivedOrgs,
  bridges,
  selectedOrg,
  selectedPersonId,
  onSelectOrg,
  onFocusPerson,
}: Props) {
  const [archivedOpen, setArchivedOpen] = useState(false)
  const [hoveredOrg, setHoveredOrg] = useState<string | null>(null)
  const focusOrg = hoveredOrg ?? selectedOrg

  // 取最多 8 个核心阵营进入顶部桥接拓扑，确保排布舒朗无重叠
  const topoGroups = useMemo(() => populatedGroups.slice(0, 8), [populatedGroups])

  const layout = useMemo(() => {
    const W = 720
    const H = topoGroups.length <= 4 ? 228 : 268
    const cx = W / 2
    const cy = H / 2
    const rx = topoGroups.length <= 3 ? 210 : 252
    const ry = topoGroups.length <= 3 ? 62 : 84
    const pos = new Map<string, { x: number; y: number }>()
    topoGroups.forEach((g, idx) => {
      if (topoGroups.length === 1) {
        pos.set(g.id, { x: cx, y: cy })
        return
      }
      const angle = -Math.PI / 2 + (idx * 2 * Math.PI) / topoGroups.length
      pos.set(g.id, {
        x: cx + Math.cos(angle) * rx,
        y: cy + Math.sin(angle) * ry,
      })
    })
    return { W, H, pos }
  }, [topoGroups])

  const topoGroupIds = useMemo(() => new Set(topoGroups.map((g) => g.id)), [topoGroups])
  const visibleBridges = useMemo(
    () => bridges.filter((b) => topoGroupIds.has(b.from) && topoGroupIds.has(b.to)),
    [bridges, topoGroupIds],
  )

  if (populatedGroups.length === 0 && archivedOrgs.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2.5 p-6 text-[var(--c-text-mute)]">
        <Shield size={28} strokeWidth={1.5} />
        <p className="text-xs">本书暂未检测到明确的组织或势力归属；可切回「人物关系图」浏览人物连线。</p>
      </div>
    )
  }

  return (
    <div className="h-full overflow-y-auto overscroll-contain p-5">
      <div className="mx-auto max-w-5xl space-y-4">
        {/* 上半区：阵营跨组桥接拓扑 */}
        {topoGroups.length >= 2 && (
          <section className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <GitBranch size={14} className="text-[var(--c-brand)]" />
                <h3 className="font-display text-sm font-bold text-[var(--c-text)]">势力与宗族桥接拓扑</h3>
              </div>
              <span className="text-[11px] tabular-nums text-[var(--c-text-mute)]">
                有效团体 {populatedGroups.length} 个
                {visibleBridges.length > 0 ? ` · ${visibleBridges.length} 条跨组关联` : ""}
              </span>
            </div>

            <div className="overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-bg)]">
              <svg
                viewBox={`0 0 ${layout.W} ${layout.H}`}
                className="block h-auto w-full"
                role="img"
                aria-label="势力组织与家庭桥接关系图"
              >
                {visibleBridges.map((b) => {
                  const p1 = layout.pos.get(b.from)
                  const p2 = layout.pos.get(b.to)
                  if (!p1 || !p2) return null
                  const hot = focusOrg ? b.from === focusOrg || b.to === focusOrg : false
                  return (
                    <line
                      key={b.id}
                      x1={p1.x}
                      y1={p1.y}
                      x2={p2.x}
                      y2={p2.y}
                      stroke={hot ? "var(--c-brand)" : "var(--c-border-strong)"}
                      strokeWidth={hot ? 2 : 1.25}
                      strokeDasharray={b.bridgePeople.length > 0 ? undefined : "4 3"}
                      strokeOpacity={focusOrg && !hot ? 0.2 : hot ? 0.92 : 0.72}
                    />
                  )
                })}

                {topoGroups.map((g) => {
                  const pt = layout.pos.get(g.id)
                  if (!pt) return null
                  const active = selectedOrg === g.id || hoveredOrg === g.id
                  const boxW = Math.min(150, Math.max(106, g.id.length * 13 + 28))
                  const boxH = 42
                  return (
                    <g
                      key={g.id}
                      onMouseEnter={() => setHoveredOrg(g.id)}
                      onMouseLeave={() => setHoveredOrg((prev) => (prev === g.id ? null : prev))}
                      onClick={() => onSelectOrg(selectedOrg === g.id ? null : g.id)}
                      style={{ cursor: "pointer" }}
                    >
                      <rect
                        x={pt.x - boxW / 2}
                        y={pt.y - boxH / 2}
                        width={boxW}
                        height={boxH}
                        rx={10}
                        fill={active ? g.color : "var(--c-surface)"}
                        stroke={g.color}
                        strokeWidth={active ? 2.2 : 1.4}
                      />
                      <text
                        x={pt.x}
                        y={pt.y - 3}
                        textAnchor="middle"
                        fontSize={12}
                        fontWeight={700}
                        fill={active ? "var(--c-brand-on, #fdfcf7)" : "var(--c-text)"}
                      >
                        {g.id.slice(0, 9)}
                      </text>
                      <text
                        x={pt.x}
                        y={pt.y + 12}
                        textAnchor="middle"
                        fontSize={10}
                        fill={active ? "var(--c-brand-on, #fdfcf7)" : "var(--c-text-mute)"}
                        opacity={active ? 0.9 : 1}
                      >
                        {g.type} · {g.memberCount}人
                      </text>
                    </g>
                  )
                })}

                {/* 焦点阵营活跃桥梁标牌画在节点上层，确保不被节点矩形遮挡半截 */}
                {focusOrg && visibleBridges.map((b) => {
                  if (b.from !== focusOrg && b.to !== focusOrg) return null
                  const p1 = layout.pos.get(b.from)
                  const p2 = layout.pos.get(b.to)
                  if (!p1 || !p2) return null
                  const mx = p1.x + (p2.x - p1.x) * 0.42
                  const my = p1.y + (p2.y - p1.y) * 0.42
                  const badgeText =
                    b.bridgePeople.length > 0
                      ? b.bridgePeople.slice(0, 2).join("·")
                      : b.label.slice(0, 6)
                  if (!badgeText) return null
                  const badgeW = Math.max(44, Math.min(92, badgeText.length * 10.5 + 14))
                  return (
                    <g
                      key={`badge-${b.id}`}
                      onClick={() => {
                        if (b.bridgePeople[0]) onFocusPerson(b.bridgePeople[0])
                      }}
                      style={{ cursor: b.bridgePeople[0] ? "pointer" : "default" }}
                    >
                      <rect
                        x={mx - badgeW / 2}
                        y={my - 9}
                        width={badgeW}
                        height={18}
                        rx={5}
                        fill="var(--c-surface)"
                        stroke="var(--c-brand)"
                        strokeWidth={1}
                      />
                      <text
                        x={mx}
                        y={my + 3.5}
                        textAnchor="middle"
                        fontSize={10}
                        fontWeight={600}
                        fill="var(--c-brand-hover)"
                      >
                        {badgeText}
                      </text>
                    </g>
                  )
                })}
              </svg>
            </div>
          </section>
        )}

        {/* 主体区：有效势力与家庭群卡 */}
        {populatedGroups.length > 0 && (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-3.5">
            {populatedGroups.map((fac) => {
              const active = selectedOrg === fac.id
              return (
                <div
                  key={fac.id}
                  onClick={() => onSelectOrg(active ? null : fac.id)}
                  className={cn(
                    "cursor-pointer rounded-2xl border bg-[var(--c-surface)] p-4 transition",
                    active
                      ? "border-[var(--c-brand)] ring-2 ring-[var(--c-brand)]/20"
                      : "border-[var(--c-border)] hover:border-[var(--c-border-strong)]",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <span
                        className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-text-soft)]"
                      >
                        <span className="size-1.5 rounded-full" style={{ background: fac.color }} aria-hidden="true" />
                        <Users size={10} />
                        {fac.type}
                      </span>
                      <h3 className="font-display mt-2 truncate text-base font-bold text-[var(--c-text)]">
                        {fac.id}
                      </h3>
                    </div>
                    <span className="shrink-0 text-[11px] tabular-nums text-[var(--c-text-mute)]">
                      {fac.memberCount} 人
                    </span>
                  </div>

                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {fac.members.map((m) => {
                      const isPersonFocused = selectedPersonId === m.name
                      return (
                        <button
                          key={m.name}
                          type="button"
                          onClick={(ev) => {
                            ev.stopPropagation()
                            onFocusPerson(m.name)
                          }}
                          className={cn(
                            "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[12px] font-medium transition active:scale-[0.97]",
                            isPersonFocused
                              ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]"
                              : "border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text)] hover:border-[var(--c-brand)] hover:bg-[var(--c-brand-faint)] hover:text-[var(--c-brand-hover)]",
                          )}
                        >
                          <span>{m.name}</span>
                          {m.role && <small className="text-[10.5px] text-[var(--c-text-mute)]">{m.role}</small>}
                        </button>
                      )
                    })}
                  </div>
                </div>
              )
            })}
          </div>
        )}

        {/* 收拢区：零成员场所/习俗/机制噪点 */}
        {archivedOrgs.length > 0 && (
          <section className="rounded-2xl border border-dashed border-[var(--c-border-strong)] bg-[var(--c-surface)]/75 p-4">
            <button
              type="button"
              onClick={() => setArchivedOpen((v) => !v)}
              className="flex w-full items-center justify-between gap-2 text-left text-xs font-semibold text-[var(--c-text-soft)] hover:text-[var(--c-text)]"
            >
              <span>
                其他已识别场所与制度条目（{archivedOrgs.length} 条，暂无固定成员归属）
              </span>
              <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-text-mute)]">
                {archivedOpen ? "收起" : "展开查看"}
                {archivedOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </span>
            </button>
            {archivedOpen && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {archivedOrgs.map((org) => (
                  <button
                    key={org.id}
                    type="button"
                    onClick={() => onSelectOrg(selectedOrg === org.name ? null : org.name)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11.5px] transition",
                      selectedOrg === org.name
                        ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]"
                        : "border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)]",
                    )}
                  >
                    <span>{org.name}</span>
                    <span className="text-[10px] text-[var(--c-text-mute)]">{org.type}</span>
                  </button>
                ))}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  )
}
