/**
 * 人物档案弹窗（居中 modal · 多Tab）
 * 2026-09-07：按作者确认改为 档案/关系/时间线/数据 四Tab——
 * 每个Tab单屏，长列表（时间线46条）默认12条+加载更多；
 * 关系图核心12节点+展开全部；Ch 统一为「第X章」。
 */
import { useEffect, useMemo, useState } from "react"
import { ChevronLeft, Database, GitFork, History, User, X } from "lucide-react"
import { fetchEntityProfile } from "@/api/client"
import { fetchEncyclopediaEntries } from "@/api/client/encyclopedia"
import type { PersonProfile } from "@/api/types"

interface Props {
  novelId: string
  name: string
  onClose: () => void
}

const REL_LABEL: Record<string, { text: string; color: string }> = {
  family: { text: "血亲", color: "#8a5a32" },
  intimate: { text: "亲密", color: "#be185d" },
  hierarchical: { text: "师承/主从", color: "#7c3aed" },
  social: { text: "社交", color: "#059669" },
  hostile: { text: "敌对", color: "#dc2626" },
  other: { text: "其他", color: "#78716c" },
}
const REL_ORDER = ["family", "intimate", "hierarchical", "social", "hostile", "other"]

const HOSTILE_TYPES = new Set(["敌对", "情敌", "宿敌", "仇人", "对手"])
const INTIMATE_TYPES = new Set([
  "夫妻", "恋人", "爱慕", "父子", "母女", "母子", "父女",
  "兄弟", "姐妹", "兄妹", "姐弟", "祖孙", "叔侄", "师徒",
  "结拜兄弟", "朋友", "表亲", "血脉", "收养", "监护",
])
const STATE_STYLE: Record<string, { text: string; bg: string; color: string }> = {
  亲密: { text: "亲密", bg: "#ecfdf5", color: "#059669" },
  紧张: { text: "紧张", bg: "#fef2f2", color: "#dc2626" },
  恶化: { text: "恶化", bg: "#fee2e2", color: "#b91c1c" },
  修复中: { text: "修复中", bg: "#fffbeb", color: "#b45309" },
  转变中: { text: "转变中", bg: "#eef2ff", color: "#4f46e5" },
  稳定: { text: "稳定", bg: "#f4efe4", color: "#a49d8c" },
}
function relationState(stages: { relation_type?: string }[]): string {
  const types = stages.map((s) => (s.relation_type || "")).filter(Boolean)
  if (types.length === 0) return ""
  const first = types[0]
  const last = types[types.length - 1]
  if (HOSTILE_TYPES.has(last)) return INTIMATE_TYPES.has(first) ? "恶化" : "紧张"
  if (HOSTILE_TYPES.has(first) && INTIMATE_TYPES.has(last)) return "修复中"
  if (first !== last) return "转变中"
  return INTIMATE_TYPES.has(last) ? "亲密" : "稳定"
}

const AVATAR_COLORS = [
  "linear-gradient(135deg,#1d4ed8,#3b82f6)",
  "linear-gradient(135deg,#b45309,#f59e0b)",
  "linear-gradient(135deg,#be185d,#ec4899)",
  "linear-gradient(135deg,#0f766e,#14b8a6)",
  "linear-gradient(135deg,#7c2d12,#c2410c)",
  "linear-gradient(135deg,#334155,#64748b)",
]
function pickColor(name: string): string {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 997
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}

/** Ch 数字 → 第X章 */
const chLabel = (n?: number) => (n ? `第${n}章` : "")

/** 关系图为布局渲染用的节点（与后端 relations 同构） */
interface RelNode {
  name: string
  type: string
  color: string
}

const STAT_LABEL: Record<string, string> = {
  chapter_count: "出现章节",
  first_chapter: "首次出场",
  last_chapter: "最近出场",
  relation_count: "关系数",
  foreshadow_count: "关联伏笔",
  appearance_count: "外貌记载",
  item_count: "物品关联",
  experience_count: "经历条数",
}
const statLabel = (k: string) => STAT_LABEL[k] ?? k

export default function PersonProfileModal({ novelId, name, onClose }: Props) {
  const [current, setCurrent] = useState(name)
  const [profile, setProfile] = useState<PersonProfile | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [entries, setEntries] = useState<{ name: string; category: string; definition: string }[]>([])
  const [tab, setTab] = useState<"bio" | "rel" | "tl" | "data">("bio")
  const [graphExpanded, setGraphExpanded] = useState(false)
  const [tlExpanded, setTlExpanded] = useState(false)

  /** 关系图/关系列表点击 → 切换为该人物档案（返回按钮由 current !== name 判断） */
  const openPerson = (n: string) => {
    if (n === current) return
    setProfile(null)
    setCurrent(n)
    setTab("bio")
  }

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    fetchEntityProfile(novelId, current, "person")
      .then((data) => {
        if (!cancelled) {
          setProfile(data as PersonProfile)
          setLoading(false)
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError("档案读取失败——请确认分析引擎已同步该角色")
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [novelId, current])

  useEffect(() => {
    if (!profile) return
    let cancelled = false
    fetchEncyclopediaEntries(novelId)
      .then(({ entries }) => {
        if (cancelled) return
        const names = [profile.name, ...profile.aliases.map((a) => a.name)]
        setEntries(
          entries.filter(
            (e) =>
              e.category !== "人物" &&
              names.some((n) => n && (e.definition || "").includes(n)) ||
              (e.name || "").includes(profile.name),
          ),
        )
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [profile, novelId])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  const relNodes: RelNode[] = useMemo(
    () =>
      (profile?.relations ?? []).map((r) => {
        const cat = r.category ?? "other"
        return {
          name: r.other_person,
          type: r.stages?.[0]?.relation_type ?? "关联",
          color: REL_LABEL[cat]?.color ?? "#78716c",
        }
      }),
    [profile],
  )

  const tlGrouped = useMemo(() => {
    const groups: { chapter: number; items: { type: string; summary: string }[] }[] = []
    for (const ex of [...(profile?.experiences ?? [])].sort((a, b) => a.chapter - b.chapter)) {
      const last = groups[groups.length - 1]
      if (last && last.chapter === ex.chapter) last.items.push({ type: ex.type || "经历", summary: ex.summary })
      else groups.push({ chapter: ex.chapter, items: [{ type: ex.type || "经历", summary: ex.summary }] })
    }
    return groups
  }, [profile])

  const visTl = tlExpanded ? tlGrouped : tlGrouped.slice(0, 3)
  const tlCount = profile?.experiences?.length ?? 0
  const relCount = profile?.relations?.length ?? 0

  const stats = Object.entries(profile?.stats ?? {})

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center p-4 sm:p-6"
      style={{ background: "rgb(35 33 29 / 0.4)", backdropFilter: "blur(5px)" }}
      onClick={onClose}
    >
      <div
        className="pm-modal flex h-full w-full max-w-[980px] max-h-[92vh] flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={`人物档案 · ${current}`}
      >
        {/* 头部 */}
        <div className="pm-head">
          <div className="flex min-w-0 items-center gap-3">
            {current !== name && (
              <button className="pm-back" onClick={() => setCurrent(name)} title="返回主人物">
                <ChevronLeft size={16} />
              </button>
            )}
            <span
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full font-display text-lg font-bold text-white"
              style={{ background: pickColor(current) }}
            >
              {(current || "?").slice(0, 1)}
            </span>
            <div className="min-w-0">
              <div className="flex items-baseline gap-2">
                <h2 className="pm-title">{current}</h2>
                {profile?.aliases && profile.aliases.length > 0 && (
                  <span className="pm-aliases">
                    {profile.aliases.map((a) => `「${a.name}」`).join(" ")}
                  </span>
                )}
              </div>
              <span className="pm-sub">人物档案 · 分析引擎 · 数据随章节同步</span>
            </div>
          </div>
          <button className="pm-x" onClick={onClose} aria-label="关闭">
            <X size={16} />
          </button>
        </div>

        {/* Tab 条 */}
        <div className="pm-tabs">
          <button role="tab" className={`pm-tab ${tab === "bio" ? "on" : ""}`} onClick={() => setTab("bio")}>
            <User size={13} /> 档案
          </button>
          <button role="tab" className={`pm-tab ${tab === "rel" ? "on" : ""}`} onClick={() => setTab("rel")}>
            <GitFork size={13} /> 关系 <span className="cnt">{relCount}</span>
          </button>
          <button role="tab" className={`pm-tab ${tab === "tl" ? "on" : ""}`} onClick={() => setTab("tl")}>
            <History size={13} /> 时间线 <span className="cnt">{tlCount}</span>
          </button>
          <button role="tab" className={`pm-tab ${tab === "data" ? "on" : ""}`} onClick={() => setTab("data")}>
            <Database size={13} /> 数据
          </button>
        </div>

        <div className="pm-body">
          {loading && <div className="pm-state">正在读取人物档案…</div>}
          {error && <div className="pm-state pm-err">{error}</div>}
          {profile && !loading && (
            <>
              {/* 档案 */}
              {tab === "bio" && (
                <div className="pm-grid2">
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">外貌特征</h3>
                    {profile.appearances.map((ap, i) => (
                      <div key={i} className="pm-ap">
                        <span className="pm-ch">{chLabel(ap.chapters?.[0])}</span>
                        <p>{ap.description}</p>
                      </div>
                    ))}
                    {profile.appearances.length === 0 && <p className="pm-empty">暂无外貌数据</p>}
                  </section>
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">能力</h3>
                    {profile.abilities.length === 0 ? (
                      <p className="pm-empty">暂无数据</p>
                    ) : (
                      Object.entries(
                        profile.abilities.reduce<Record<string, typeof profile.abilities>>((m, ab) => {
                          ;(m[ab.dimension ?? "能力"] ??= []).push(ab)
                          return m
                        }, {}),
                      ).map(([dim, list]) => (
                        <div key={dim} className="pm-ap">
                          <span className="pm-ch">{dim}</span>
                          <p>
                            {list.map((ab, i) => (
                              <span key={i}>
                                <b>{ab.name}</b>：{ab.description}
                                {i < list.length - 1 ? <br /> : null}
                              </span>
                            ))}
                          </p>
                        </div>
                      ))
                    )}
                  </section>
                </div>
              )}

              {/* 关系 */}
              {tab === "rel" && (
                <div className="pm-grid2">
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">关系图</h3>
                    <RelGraph nodes={relNodes} center={current} expanded={graphExpanded} onOpen={openPerson} />
                    <div className="pm-graph-tip">点击节点 = 切换人物档案 · 共 {relCount} 段关系</div>
                    <div className="pm-graph-more">
                      {relCount > 12 && (
                        <button onClick={() => setGraphExpanded((v) => !v)}>
                          {graphExpanded ? "收起（回到核心 12）▴" : `展开全部关系（${relCount}）▾`}
                        </button>
                      )}
                    </div>
                  </section>
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">关系列表</h3>
                    {REL_ORDER.filter((c) => profile.relations.some((r) => r.category === c)).map((cat) => {
                      const label = REL_LABEL[cat]
                      const list = profile.relations.filter((r) => r.category === cat)
                      return (
                        <div key={cat} className="pm-rel-grp">
                          <div className="pm-rel-head" style={{ color: label.color }}>
                            <span className="pm-dot" style={{ background: label.color }} />
                            {label.text}
                          </div>
                          {list.map((r) => {
                            const st = r.stages?.[0]
                            const state = relationState(r.stages || [])
                            const style = STATE_STYLE[state]
                            return (
                              <button key={r.other_person} className="pm-rel" onClick={() => openPerson(r.other_person)}>
                                <span className="pm-rel-n" style={{ color: label.color }}>
                                  {r.other_person}
                                </span>
                                <span className="pm-rel-t">— {st?.relation_type ?? "关联"}</span>
                                {state && style && (
                                  <span className="pm-rel-state" style={{ background: style.bg, color: style.color }}>
                                    {style.text}
                                  </span>
                                )}
                                {st?.evidence && <span className="pm-rel-ev">查看证据 ›</span>}
                              </button>
                            )
                          })}
                        </div>
                      )
                    })}
                    {relCount === 0 && <p className="pm-empty">暂无关系数据</p>}
                  </section>
                </div>
              )}

              {/* 时间线 */}
              {tab === "tl" && (
                <section className="pm-sec">
                  <h3 className="pm-sec-t">时间线 · 共 {tlCount} 条{!tlExpanded && tlCount > 0 ? "（显示前 3 个章节组）" : ""}</h3>
                  {visTl.map((g) => (
                    <div key={g.chapter}>
                      <div className="pm-tl-sec-dot">第 {g.chapter} 章</div>
                      <div className="pm-timeline">
                        {g.items.map((it, i) => (
                          <div key={i} className="pm-tl">
                            <span className="pm-tl-node" />
                            <div className="pm-tl-meta">
                              <span className="pm-tl-ch">第{g.chapter}章</span>
                              <span className="pm-tl-type">{it.type}</span>
                            </div>
                            <p>{it.summary}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                  {tlCount === 0 && <p className="pm-empty">暂无经历</p>}
                  {tlCount > 0 && (
                    <div className="pm-loadmore">
                      <button onClick={() => setTlExpanded((v) => !v)}>
                        {tlExpanded ? "收起（回到前 3 组）▴" : `展开全部（${tlCount} 条）▾`}
                      </button>
                    </div>
                  )}
                </section>
              )}

              {/* 数据 */}
              {tab === "data" && (
                <div className="pm-grid2">
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">数据统计</h3>
                    {stats.length === 0 ? (
                      <p className="pm-empty">暂无数据</p>
                    ) : (
                      <div className="pm-stats">
                        {stats.map(([k, v]) => (
                          <div key={k} className="pm-stat">
                            <b>{v}</b>
                            <span>{statLabel(k)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">物品关系</h3>
                    {profile.items.length === 0 ? (
                      <p className="pm-empty">暂无数据</p>
                    ) : (
                      profile.items.map((it, i) => (
                        <div key={i} className="pm-ap">
                          <span className="pm-ch">{chLabel(it.chapter)}</span>
                          <p>
                            <b>{it.item_name}</b>：{it.description}
                          </p>
                        </div>
                      ))
                    )}
                  </section>
                  {entries.length > 0 && (
                    <section className="pm-sec">
                      <h3 className="pm-sec-t">百科</h3>
                      {entries.slice(0, 5).map((e) => (
                        <div key={e.name} className="pm-ap">
                          <span className="pm-ch">{e.category}</span>
                          <p>
                            <b>{e.name}</b>：{e.definition.slice(0, 90)}
                            {e.definition.length > 90 ? "…" : ""}
                          </p>
                        </div>
                      ))}
                    </section>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}

/** 迷你关系图：中心人物 + 周边（核心12，可展开；半径自适应防重叠） */
function RelGraph({
  nodes,
  center,
  expanded,
  onOpen,
}: {
  nodes: RelNode[]
  center: string
  expanded: boolean
  onOpen: (n: string) => void
}) {
  const view = expanded ? nodes : nodes.slice(0, 12)
  const W = 320
  const H = 250
  const CX = 140
  const CY = 122
  const n = view.length
  if (n === 0) return <p className="pm-empty">暂无关系图</p>
  const R = Math.min(92, (Math.min(W, H) - 66) / 2)
  const deg = 360 / n
  const nodeR = n > 14 ? 15 : 18
  return (
    <div className="pm-graph">
      <svg viewBox={`0 0 ${W} ${H}`} style={{ display: "block", width: "100%" }}>
        {view.map((r, i) => {
          const a = ((deg * i - 90) * Math.PI) / 180
          const x = CX + R * Math.cos(a)
          const y = CY + R * Math.sin(a)
          return (
            <line key={`l${i}`} x1={CX} y1={CY} x2={x} y2={y} stroke={r.color} strokeOpacity={0.45} strokeWidth={1.6} />
          )
        })}
        {view.map((r, i) => {
          const a = ((deg * i - 90) * Math.PI) / 180
          const x = CX + R * Math.cos(a)
          const y = CY + R * Math.sin(a)
          const short = r.name.length > 2 ? r.name.slice(0, 2) : r.name
          return (
            <g key={r.name} style={{ cursor: "pointer" }} onClick={() => onOpen(r.name)}>
              <circle cx={x} cy={y} r={nodeR} fill="var(--c-surface)" stroke={r.color} strokeWidth={2.2} />
              <text x={x} y={y + 3.5} textAnchor="middle" fontSize={9.5} fontWeight={700} fill={r.color}>
                {short}
              </text>
              <title>{`${r.name} · ${r.type}`}</title>
            </g>
          )
        })}
        <circle cx={CX} cy={CY} r={30} fill="var(--c-brand)" fillOpacity={0.14} stroke="var(--c-brand)" strokeWidth={2.4} />
        <text x={CX} y={CY - 2} textAnchor="middle" fontSize={10} fontWeight={800} fill="var(--c-brand-hover)">
          {center}
        </text>
        <text x={CX} y={CY + 12} textAnchor="middle" fontSize={8.5} fill="var(--c-text-mute)">
          中心人物
        </text>
      </svg>
    </div>
  )
}
