/**
 * 人物档案弹窗（居中 modal · 板块化重做）
 * 2026-09-07：人物页点击卡片打开，替代右侧抽屉——
 * 外貌特征 / 人物关系（可切换人物）/ 能力 / 物品关系 /
 * 经历时间线 / 数据统计 / 迷你关系图 / 相关百科。
 */
import { useEffect, useMemo, useState } from "react"
import { ChevronLeft, X } from "lucide-react"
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

/** 关系状态（与后端 _relation_state 同规则）：从 stages 类型序列推 */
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

export default function PersonProfileModal({ novelId, name, onClose }: Props) {
  const [current, setCurrent] = useState(name)
  const [profile, setProfile] = useState<PersonProfile | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [entries, setEntries] = useState<{ name: string; category: string; definition: string }[]>([])

  // 关系内点击切换人物
  const openPerson = (n: string) => setCurrent(n)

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

  // 相关百科：词条定义中提到该人物（或别名）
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
              names.some((n) => n && (e.definition || "").includes(n) || (e.name || "").includes(profile.name)),
          ),
        )
      })
      .catch(() => {
        /* 百科缺失不阻塞 */
      })
    return () => {
      cancelled = true
    }
  }, [profile, novelId])

  const related = useMemo(
    () => (profile?.relations ?? []).map((r) => r.other_person),
    [profile],
  )

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center p-4 sm:p-6"
      style={{ background: "rgb(35 33 29 / 0.4)", backdropFilter: "blur(5px)" }}
      onClick={onClose}
    >
      <div
        className="pm-modal flex h-full w-full max-w-[920px] max-h-[86vh] flex-col overflow-hidden"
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

        {/* 主体 */}
        <div className="pm-body">
          {loading && <div className="pm-state">正在读取人物档案…</div>}
          {error && <div className="pm-state pm-err">{error}</div>}
          {profile && !loading && (
            <div className="pm-grid">
              {/* ── 左列 ── */}
              <div className="pm-col space-y-4">
                {/* 外貌特征 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">外貌特征</h3>
                  {profile.appearances.map((ap, i) => (
                    <div key={i} className="pm-block">
                      <span className="pm-ch">{`Ch.${ap.chapters[0] ?? "?"}`}</span>
                      <p className="pm-p">{ap.description}</p>
                    </div>
                  ))}
                  {profile.appearances.length === 0 && <p className="pm-empty">暂无外貌数据</p>}
                </section>

                {/* 人物关系（可切换） */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">人物关系</h3>
                  {REL_ORDER.filter((c) => profile.relations.some((r) => r.category === c)).map((cat) => {
                    const label = REL_LABEL[cat]
                    const list = profile.relations.filter((r) => r.category === cat)
                    return (
                      <div key={cat} className="pm-block">
                        <div className="pm-rel-head" style={{ color: label.color }}>
                          <span className="pm-dot" style={{ background: label.color }} />
                          {label.text}
                        </div>
                        <div className="pm-rel-list">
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
                                  <span
                                    className="pm-rel-state"
                                    style={{ background: style.bg, color: style.color }}
                                  >
                                    {style.text}
                                  </span>
                                )}
                                {st?.evidence && <span className="pm-rel-ev">查看证据 ›</span>}
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    )
                  })}
                  {related.length === 0 && <p className="pm-empty">暂无关系数据</p>}
                </section>

                {/* 能力 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">能力</h3>
                  {profile.abilities.length === 0 ? (
                    <p className="pm-empty">暂无数据</p>
                  ) : (
                    Object.entries(
                      profile.abilities.reduce<Record<string, typeof profile.abilities>>((m, ab) => {
                        ;(m[ab.dimension] ??= []).push(ab)
                        return m
                      }, {}),
                    ).map(([dim, list]) => (
                      <div key={dim} className="pm-block">
                        <div className="pm-rel-head" style={{ color: "#059669" }}>
                          <span className="pm-dot" style={{ background: "#059669" }} />
                          {dim || "能力"}
                        </div>
                        {list.map((ab, i) => (
                          <p key={i} className="pm-p">
                            <b>{ab.name}</b>：{ab.description}
                          </p>
                        ))}
                      </div>
                    ))
                  )}
                </section>
              </div>

              {/* ── 右列 ── */}
              <div className="pm-col space-y-4">
                {/* 迷你关系图 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">关系图</h3>
                  <MiniGraph center={current} relations={profile.relations} onOpen={openPerson} />
                </section>

                {/* 经历时间线 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">时间线</h3>
                  {profile.experiences.length === 0 ? (
                    <p className="pm-empty">暂无经历</p>
                  ) : (
                    <div className="pm-timeline">
                      {[...profile.experiences]
                        .sort((a, b) => a.chapter - b.chapter)
                        .map((ex, i) => (
                          <div key={i} className="pm-tl-item">
                            <span className="pm-tl-node" />
                            <div>
                              <div className="pm-tl-meta">
                                <span className="pm-tl-ch">Ch.{ex.chapter}</span>
                                <span className="pm-tl-type">{ex.type || "经历"}</span>
                              </div>
                              <p className="pm-p">{ex.summary}</p>
                            </div>
                          </div>
                        ))}
                    </div>
                  )}
                </section>

                {/* 物品关系 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">物品关系</h3>
                  {profile.items.length === 0 ? (
                    <p className="pm-empty">暂无数据</p>
                  ) : (
                    profile.items.map((it, i) => (
                      <div key={i} className="pm-block">
                        <div className="pm-tl-meta">
                          <span className="pm-tl-ch">Ch.{it.chapter}</span>
                          <span className="pm-tl-type">{it.item_type || "物品"}</span>
                        </div>
                        <p className="pm-p">
                          <b>{it.item_name}</b>：{it.description}
                        </p>
                      </div>
                    ))
                  )}
                </section>

                {/* 数据统计 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">数据统计</h3>
                  <div className="pm-stats">
                    {Object.entries(profile.stats ?? {}).map(([k, v]) => (
                      <div key={k} className="pm-stat">
                        <b>{v}</b>
                        <span>{k}</span>
                      </div>
                    ))}
                    {Object.keys(profile.stats ?? {}).length === 0 && <p className="pm-empty">暂无数据</p>}
                  </div>
                </section>

                {/* 相关百科 */}
                <section className="pm-sec">
                  <h3 className="pm-sec-t">百科</h3>
                  {entries.length === 0 ? (
                    <p className="pm-empty">暂无相关词条</p>
                  ) : (
                    entries.slice(0, 5).map((e) => (
                      <div key={e.name} className="pm-block">
                        <div className="pm-tl-meta">
                          <span className="pm-tl-type">{e.category}</span>
                        </div>
                        <p className="pm-p">
                          <b>{e.name}</b>：{e.definition.slice(0, 90)}
                          {e.definition.length > 90 ? "…" : ""}
                        </p>
                      </div>
                    ))
                  )}
                </section>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/** 迷你关系图：中心人物 + 周边关系（颜色=类别），可点击切换 */
function MiniGraph({
  center,
  relations,
  onOpen,
}: {
  center: string
  relations: PersonProfile["relations"]
  onOpen: (n: string) => void
}) {
  if (relations.length === 0) return <p className="pm-empty">暂无关系图</p>
  const R = 92
  const CX = 110
  const CY = 95
  const deg = 360 / relations.length
  const nodes = relations.map((r, i) => {
    const a = ((deg * i - 90) * Math.PI) / 180
    const color = REL_LABEL[r.category]?.color ?? "#78716c"
    return {
      x: CX + R * Math.cos(a),
      y: CY + R * Math.sin(a),
      ...r,
      color,
    }
  })
  return (
    <div className="pm-graph">
      <svg viewBox="0 0 220 190" className="w-full">
        {nodes.map((n) => (
          <line key={n.other_person} x1={CX} y1={CY} x2={n.x} y2={n.y} stroke={n.color} strokeOpacity={0.4} strokeWidth={1.5} />
        ))}
        {nodes.map((n) => (
          <circle key={n.other_person} cx={n.x} cy={n.y} r={17} fill="var(--c-surface)" stroke={n.color} strokeWidth={2} />
        ))}
        <circle cx={CX} cy={CY} r={24} fill="var(--c-brand)" fillOpacity={0.12} stroke="var(--c-brand)" strokeWidth={2} />
      </svg>
      <div className="pm-graph-c" style={{ left: `${(CX / 220) * 100}%`, top: `${(CY / 190) * 100}%` }}>
        {center}
      </div>
      {nodes.map((n) => (
        <button
          key={n.other_person}
          className="pm-graph-n"
          style={{ left: `${(n.x / 220) * 100}%`, top: `${(n.y / 190) * 100}%`, color: n.color }}
          onClick={() => onOpen(n.other_person)}
          title={n.other_person}
        >
          {n.other_person.slice(0, 2)}
        </button>
      ))}
    </div>
  )
}
