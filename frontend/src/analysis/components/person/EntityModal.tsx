/**
 * 实体档案弹窗（居中 · 分类型）
 * 2026-09-07（PM串联改造）：
 * - 人物 → 四Tab档案（复用 PersonProfileModal 的结构）
 * - 地点/物品/组织 → 各自单页型弹窗（描述/相关人物/章节）
 * - 串联：人物弹窗内可跳「关系图定位此人」「只看此人时间线」（整页），
 *   关系列表点击切人物；地点/物品弹窗内列相关人物可点开其档案。
 * 侧边 EntityCardDrawer 的替代：世界观内所有实体档案统一走居中弹窗。
 */
import { useEffect, useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { ChevronLeft, Database, GitFork, History, Network, User, X } from "lucide-react"
import { fetchEntityProfile } from "@/api/client"
import { AliasEditControls } from "@/components/entity-cards/AliasEditControls"
import { fetchEncyclopediaEntries } from "@/api/client/encyclopedia"
import type { EntityProfile, PersonProfile } from "@/api/types"

export interface EntityModalTarget {
  type: "person" | "location" | "item" | "org"
  name: string
}

interface Props {
  novelId: string
  type: EntityModalTarget["type"]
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
const TYPE_LABEL: Record<EntityModalTarget["type"], string> = {
  person: "人物档案",
  location: "地点档案",
  item: "物品档案",
  org: "组织档案",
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
const CATEGORY_LABEL: Record<string, string> = {
  person: "人物",
  location: "地点",
  item: "物品",
  org: "组织",
  concept: "概念",
  event: "事件",
  organization: "组织",
}
const categoryLabel = (c: string) => CATEGORY_LABEL[c] ?? c
const chLabel = (n?: number) => (n ? `第${n}章` : "")

interface RelNode {
  name: string
  type: string
  color: string
}

export default function EntityModal({ novelId, type, name, onClose }: Props) {
  const navigate = useNavigate()
  const [current, setCurrent] = useState(name)
  const [currentType, setCurrentType] = useState<EntityModalTarget["type"]>(type)
  const [profile, setProfile] = useState<EntityProfile | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [entries, setEntries] = useState<{ name: string; category: string; definition: string }[]>([])
  const [tab, setTab] = useState<"bio" | "rel" | "tl" | "data">("bio")
  const [graphExpanded, setGraphExpanded] = useState(false)
  const [tlExpanded, setTlExpanded] = useState(false)
  const [evidenceOpen, setEvidenceOpen] = useState<string[]>([])
  /** 别名合并/拆分/改名后 +1，驱动档案重新拉取。 */
  const [reloadNonce, setReloadNonce] = useState(0)

  const isPerson = currentType === "person"

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    fetchEntityProfile(novelId, current, currentType)
      .then((data) => {
        if (!cancelled) {
          setProfile(data as unknown as EntityProfile)
          setLoading(false)
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError("档案读取失败——请确认分析引擎已同步该条目")
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [novelId, current, currentType, reloadNonce])

  useEffect(() => {
    if (!profile) return
    let cancelled = false
    fetchEncyclopediaEntries(novelId)
      .then(({ entries }) => {
        if (cancelled) return
        const names = [
          profile.name,
          ...(profile.type === "person" ? (profile.aliases?.map((a) => a.name) ?? []) : []),
        ]
        setEntries(
          entries.filter(
            (e) =>
              // 词条自己/自己的别名不进「关联」——「城里 → 关联人物：城里」是审计抓过的坑
              !names.includes(e.name) &&
              (e.category !== "人物" || currentType !== "person") &&
              (names.some((n) => n && (e.definition || "").includes(n)) ||
                (e.name || "").includes(profile.name)),
          ),
        )
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [profile, novelId, currentType])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  /** 切换到另一个实体（人物↔地点/物品/组织均可） */
  const openEntity = (n: string, t: EntityModalTarget["type"]) => {
    setProfile(null)
    setCurrent(n)
    setCurrentType(t)
    setTab("bio")
    // 切到另一个实体时清空证据展开态：否则新实体的关系里若出现同名人物，
    // 那条证据会"先天展开"，而且叠加 toggle 缺失时根本收不起来。
    setEvidenceOpen([])
  }

  /** 串联：跳整页视图（关系图定位此人 / 只看此人时间线） */
  const gotoSurface = (surface: "graph" | "timeline") => {
    if (!isPerson) return
    onClose()
    navigate(`/${surface}/${novelId}?focus=${encodeURIComponent(current)}`)
  }

  const person = profile as PersonProfile | null
  const relNodes: RelNode[] = useMemo(
    () =>
      (isPerson ? (person?.relations ?? []) : []).map((r) => {
        const cat = r.category ?? "other"
        return {
          name: r.other_person,
          type: r.stages?.[0]?.relation_type ?? "关联",
          color: REL_LABEL[cat]?.color ?? "#78716c",
        }
      }),
    [person, isPerson],
  )

  const tlGrouped = useMemo(() => {
    const groups: { chapter: number; items: { type: string; summary: string }[] }[] = []
    for (const ex of [...(person?.experiences ?? [])].sort((a, b) => a.chapter - b.chapter)) {
      const last = groups[groups.length - 1]
      if (last && last.chapter === ex.chapter) last.items.push({ type: ex.type || "经历", summary: ex.summary })
      else groups.push({ chapter: ex.chapter, items: [{ type: ex.type || "经历", summary: ex.summary }] })
    }
    return groups
  }, [person])

  const visTl = tlExpanded ? tlGrouped : tlGrouped.slice(0, 3)
  const tlCount = person?.experiences?.length ?? 0
  const relCount = person?.relations?.length ?? 0
  const stats = Object.entries((profile?.stats as Record<string, number>) ?? {})
  const personTabs = isPerson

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
        aria-label={`${TYPE_LABEL[currentType]} · ${current}`}
      >
        {/* 头部 */}
        <div className="pm-head">
          <div className="flex min-w-0 items-center gap-3">
            {current !== name && (
              <button className="pm-back" onClick={() => { setProfile(null); setCurrent(name); setCurrentType(type) }} title="返回">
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
                {person?.aliases && person.aliases.length > 0 && (
                  <span className="pm-aliases">
                    {person.aliases.map((a) => `「${a.name}」`).join(" ")}
                  </span>
                )}
              </div>
              <span className="pm-sub">{TYPE_LABEL[currentType]} · 分析引擎 · 数据随章节同步</span>
            </div>
          </div>
          <div className="flex items-center gap-1">
            {profile && (
              <AliasEditControls
                novelId={novelId}
                profile={profile}
                onChanged={() => setReloadNonce((n) => n + 1)}
                onNavigate={(n, t) => openEntity(n, t as EntityModalTarget["type"])}
              />
            )}
            <button className="pm-x" onClick={onClose} aria-label="关闭">
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Tab 条（仅人物；地点/物品/组织单页） */}
        {personTabs && (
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
        )}

        <div className="pm-body">
          {loading && <div className="pm-state">正在读取档案…</div>}
          {error && <div className="pm-state pm-err">{error}</div>}
          {profile && !loading && (
            <>
              {isPerson ? (
                <>
                  {/* 档案 Tab */}
                  {tab === "bio" && (
                    <div className="pm-grid2">
                      <section className="pm-sec">
                        <h3 className="pm-sec-t">外貌特征</h3>
                        {person!.appearances.map((ap, i) => (
                          <div key={i} className="pm-ap">
                            <span className="pm-ch">{chLabel(ap.chapters?.[0])}</span>
                            <p>{ap.description}</p>
                          </div>
                        ))}
                        {person!.appearances.length === 0 && <p className="pm-empty">暂无外貌数据</p>}
                      </section>
                      <section className="pm-sec">
                        <h3 className="pm-sec-t">能力</h3>
                        {person!.abilities.length === 0 ? (
                          <p className="pm-empty">暂无数据</p>
                        ) : (
                          Object.entries(
                            person!.abilities.reduce<Record<string, PersonProfile["abilities"]>>((m, ab) => {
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

                  {/* 关系 Tab */}
                  {tab === "rel" && (
                    <div className="pm-grid2">
                      <section className="pm-sec">
                        <h3 className="pm-sec-t">关系图</h3>
                        <RelGraph nodes={relNodes} center={current} expanded={graphExpanded} onOpen={(n) => openEntity(n, "person")} />
                        <div className="pm-graph-tip">点击节点 = 切换人物档案 · 共 {relCount} 段关系</div>
                        <div className="pm-graph-more">
                          {relCount > 12 && (
                            <button onClick={() => setGraphExpanded((v) => !v)}>
                              {graphExpanded ? "收起（回到核心 12）▴" : `展开全部关系（${relCount}）▾`}
                            </button>
                          )}
                        </div>
                        <div className="pm-graph-more">
                          <button onClick={() => gotoSurface("graph")}>
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <Network size={11} /> 在全书关系图定位此人
                            </span>
                          </button>
                        </div>
                      </section>
                      <section className="pm-sec">
                        <h3 className="pm-sec-t">关系列表</h3>
                        {REL_ORDER.filter((c) => person!.relations.some((r) => r.category === c)).map((cat) => {
                          const label = REL_LABEL[cat]
                          const list = person!.relations.filter((r) => r.category === cat)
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
                                  <div key={r.other_person} className="pm-rel-wrap">
                                    <button className="pm-rel" onClick={() => openEntity(r.other_person, "person")}>
                                      <span className="pm-rel-n" style={{ color: label.color }}>
                                        {r.other_person}
                                      </span>
                                      <span className="pm-rel-t">— {st?.relation_type ?? "关联"}</span>
                                      {state && style && (
                                        <span className="pm-rel-state" style={{ background: style.bg, color: style.color }}>
                                          {style.text}
                                        </span>
                                      )}
                                      {st?.evidence && (
                                        <button
                                          className="pm-rel-ev"
                                          onClick={(ev) => {
                                            ev.stopPropagation()
                                            setEvidenceOpen((prev) =>
                                              prev.includes(r.other_person)
                                                ? prev.filter((n) => n !== r.other_person)
                                                : [...prev, r.other_person],
                                            )
                                          }}
                                        >
                                          {evidenceOpen.includes(r.other_person) ? "收起证据 ▴" : "查看证据 ›"}
                                        </button>
                                      )}
                                    </button>
                                    {st?.evidence && evidenceOpen.includes(r.other_person) && (
                                      <div className="pm-rel-proof">{st.evidence}</div>
                                    )}
                                  </div>
                                )
                              })}
                            </div>
                          )
                        })}
                        {relCount === 0 && <p className="pm-empty">暂无关系数据</p>}
                      </section>
                    </div>
                  )}

                  {/* 时间线 Tab */}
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
                          <button style={{ marginLeft: 8 }} onClick={() => gotoSurface("timeline")}>
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <History size={11} /> 全书时间线只看此人
                            </span>
                          </button>
                        </div>
                      )}
                    </section>
                  )}

                  {/* 数据 Tab */}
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
                        {person!.items.length === 0 ? (
                          <p className="pm-empty">暂无数据</p>
                        ) : (
                          person!.items.map((it, i) => (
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
                              <span className="pm-ch">{categoryLabel(e.category)}</span>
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
              ) : (
                /* ── 地点/物品/组织：单页档案 ── */
                <div className="pm-grid2">
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">描述</h3>
                    {(profile as unknown as { descriptions?: { chapter: number; description: string }[] }).descriptions?.length ? (
                      (profile as unknown as { descriptions: { chapter: number; description: string }[] }).descriptions.map((d, i) => (
                        <div key={i} className="pm-ap">
                          <span className="pm-ch">{chLabel(d.chapter)}</span>
                          <p>{d.description}</p>
                        </div>
                      ))
                    ) : (
                      <p className="pm-empty">暂无描述</p>
                    )}
                  </section>
                  <section className="pm-sec">
                    <h3 className="pm-sec-t">关联人物</h3>
                    {entries.length === 0 ? (
                      <p className="pm-empty">暂无关联信息</p>
                    ) : (
                      entries.slice(0, 6).map((e) => (
                        <div key={e.name} className="pm-ap">
                          <span className="pm-ch">{categoryLabel(e.category)}</span>
                          <p>
                            <b>{e.name}</b>：{e.definition.slice(0, 90)}
                            {e.definition.length > 90 ? "…" : ""}
                          </p>
                        </div>
                      ))
                    )}
                  </section>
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
        <text x={CX} y={CY + 12} textAnchor="middle" fontSize={8.5} fill="var(--c-brand-hover)">
          中心人物
        </text>
      </svg>
    </div>
  )
}
