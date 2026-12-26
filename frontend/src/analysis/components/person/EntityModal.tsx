/**
 * 实体档案弹窗（居中 · 分类型）
 * 2026-09-07（PM串联改造）：
 * - 人物 → 四Tab档案（复用 PersonProfileModal 的结构）
 * - 地点/物品/组织 → 各自单页型弹窗（描述/相关人物/章节）
 * - 串联：人物弹窗内可跳「关系图定位此人」「只看此人时间线」（整页），
 *   关系列表点击切人物；地点/物品弹窗内列相关人物可点开其档案。
 * 侧边 EntityCardDrawer 的替代：世界观内所有实体档案统一走居中弹窗。
 *
 * 2026-09-17（首屏重排）——依据是这本《许三观卖血记》的真实档案：
 * 外貌 6 / 能力 0 / 关系 18 / 经历 152 / 物品 46。
 * 此前「档案」tab 只装外貌 + 能力，于是首屏 = 6 行外貌流水，而 152 条经历、
 * 46 条物品、18 条关系全埋在 tab 之后 —— 打开一个角色，第一眼看到的是价值最低的内容。
 * 本次改动：
 * - 头部：元信息由纯文本改为数据条（出场/首现/关系/经历/物品），并补 conflict/编辑标记；
 * - 新增常驻「关系条」（Top 5 + 其余 N 段，可点切人）——关系是探索入口，
 *   地点档案早就把「到过这里的人」做成可点 chip 了，人物不该落后；
 * - 首屏改为「最近经历（带地点 chip）→ 外貌（折叠，只留最新一条）」；
 * - 渲染此前被丢弃的 experiences[].location 与 edit_status/conflict；
 * - 「数据」tab 拆解：物品独立成 tab（46 条是内容不是数据），
 *   统计并入头部数据条，百科条目堆料区块删除（语义混乱，且只给 5 条无出口）；
 * - 关系图从手绘 SVG 换成 EntityRelationGraph（复用项目已有的 react-force-graph-2d，
 *   与人物工作台/势力页同一套渲染），点节点可平滑居中。
 */
import { useEffect, useMemo, useState } from "react"
import AppModal from "../../../components/shared/AppModal"
import { useNavigate } from "react-router-dom"
import { ChevronLeft, GitFork, History, MapPin, Network, Package, User, X } from "lucide-react"
import { fetchEntityProfile } from "@/api/client"
import { AliasEditControls } from "@/components/entity-cards/AliasEditControls"
import { fetchConceptDetail, fetchEncyclopediaEntries } from "@/api/client/encyclopedia"
import { EntityRelationGraph } from "@/components/visualization/EntityRelationGraph"
import {
  RELATION_STATE_STYLES,
  classifyRelationState,
  formatChapterSpan,
  resolveRelationStage,
  summarizePersonItems,
} from "@/lib/personUtils"
import type { EntityProfile, EntityType, ItemProfile, LocationProfile, OrgProfile, PersonProfile } from "@/api/types"

export interface EntityModalTarget {
  type: EntityType
  name: string
}

interface ConceptDetailData {
  name: string
  category?: string
  definition?: string
  first_chapter?: number
  edited?: boolean
  excerpts?: { chapter: number; text: string }[]
  related_concepts?: string[]
  related_entities?: { name: string; type: string; chapter?: number }[]
}

interface Props {
  novelId: string
  type: EntityModalTarget["type"]
  name: string
  initialTab?: EntityTab
  onClose: () => void
}

type EntityTab = "bio" | "rel" | "tl" | "items"

const REL_LABEL: Record<string, { text: string; color: string }> = {
  family: { text: "血亲", color: "var(--viz-kin, #8a5a32)" },
  intimate: { text: "亲密", color: "var(--viz-bond, #a64d4d)" },
  hierarchical: { text: "师承/主从", color: "var(--viz-hier, #9c6f38)" },
  social: { text: "社交", color: "var(--viz-ally, #3f6b54)" },
  hostile: { text: "敌对", color: "var(--viz-foe, #a8383b)" },
  other: { text: "其他", color: "var(--c-text-soft)" },
}
const REL_ORDER = ["family", "intimate", "hierarchical", "social", "hostile", "other"]

/**
 * 头像色板：纸墨暖色系，按名字哈希恒定（同一个人颜色永远一样）。
 * 早先是蓝→亮蓝的双色渐变 —— 全弹窗唯一跳出暖纸体系的元素，也是最典型的 AI 味。
 */
const AVATAR_COLORS = ["#8a5a32", "#a8563a", "#8a6526", "#63703c", "#4f6b63", "#5f6a7d"]
function pickColor(name: string): string {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 997
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}
const TYPE_LABEL: Record<EntityType, string> = {
  person: "人物档案",
  location: "地点档案",
  item: "物品档案",
  org: "组织档案",
  concept: "概念与规则",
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
  // 非人物实体的 stats 键（地点/物品/组织各自产出，见 entity_aggregator/{location,item,org}.py）。
  // 2026-09-17 起这几项进了头部数据条，缺标签会直接把英文键名显示给作者。
  visitor_count: "到访人物",
  event_count: "相关事件",
  flow_count: "流转记录",
  member_event_count: "成员事件",
}
const statLabel = (k: string) => STAT_LABEL[k] ?? k
/** 供非人物档案的「相关条目」用（地点/物品/组织均在用，删不得）。 */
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

export default function EntityModal({ novelId, type, name, initialTab = "bio", onClose }: Props) {
  const navigate = useNavigate()
  const [current, setCurrent] = useState(name)
  const [currentType, setCurrentType] = useState<EntityModalTarget["type"]>(type)
  const [profile, setProfile] = useState<EntityProfile | null>(null)
  const [conceptDetail, setConceptDetail] = useState<ConceptDetailData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [entries, setEntries] = useState<{ name: string; category: string; definition: string }[]>([])
  const [tab, setTab] = useState<EntityTab>(initialTab)
  const [apExpanded, setApExpanded] = useState(false)
  const [tlExpanded, setTlExpanded] = useState(false)
  const [itemsExpanded, setItemsExpanded] = useState(false)
  const [itemsRawMode, setItemsRawMode] = useState(false)
  const [evidenceOpen, setEvidenceOpen] = useState<string[]>([])
  /** 别名合并/拆分/改名后 +1，驱动档案重新拉取。 */
  const [reloadNonce, setReloadNonce] = useState(0)

  const isPerson = currentType === "person"
  const isConcept = currentType === "concept"

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    setConceptDetail(null)
    if (isConcept) {
      setProfile(null)
      fetchConceptDetail(novelId, current)
        .then((data) => {
          if (!cancelled) {
            setConceptDetail(data as unknown as ConceptDetailData)
            setLoading(false)
          }
        })
        .catch(() => {
          if (!cancelled) {
            setError("概念设定读取失败——请确认该条目尚存在")
            setLoading(false)
          }
        })
      return () => {
        cancelled = true
      }
    }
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
  }, [novelId, current, currentType, isConcept, reloadNonce])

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



  /** 切换到另一个实体（人物↔地点/物品/组织均可） */
  const openEntity = (n: string, t: EntityModalTarget["type"]) => {
    setProfile(null)
    setCurrent(n)
    setCurrentType(t)
    setTab("bio")
    setItemsRawMode(false)
    setItemsExpanded(false)
    // 切到另一个实体时清空证据展开态：否则新实体的关系里若出现同名人物，
    // 那条证据会"先天展开"，而且叠加 toggle 缺失时根本收不起来。
    setEvidenceOpen([])
  }

  /** 串联：跳整页视图（关系图定位此人 / 只看此人时间线） */
  const gotoSurface = (surface: "graph" | "timeline") => {
    if (!isPerson) return
    onClose()
    const target = encodeURIComponent(current)
    navigate(surface === "graph" ? `/graph/${novelId}?focus=${target}` : `/persons/${novelId}?person=${target}&section=history`)
  }

  const person = profile as PersonProfile | null
  const uniqueItems = useMemo(
    () => (isPerson ? summarizePersonItems(person?.items) : []),
    [person?.items, isPerson],
  )
  const relNodes: RelNode[] = useMemo(
    () =>
      (isPerson ? (person?.relations ?? []) : []).map((r) => {
        const cat = r.category ?? "other"
        const resolved = resolveRelationStage(r.stages)
        return {
          name: r.other_person,
          type: resolved.currentType,
          color: REL_LABEL[cat]?.color ?? "#78716c",
        }
      }),
    [person, isPerson],
  )

  const tlGrouped = useMemo(() => {
    // items 里带上 location —— 此前分组时把它丢了，152 条经历全成了裸文本
    const groups: {
      chapter: number
      items: { type: string; summary: string; location: string | null }[]
    }[] = []
    for (const ex of [...(person?.experiences ?? [])].sort((a, b) => a.chapter - b.chapter)) {
      const item = { type: ex.type || "经历", summary: ex.summary, location: ex.location ?? null }
      const last = groups[groups.length - 1]
      if (last && last.chapter === ex.chapter) last.items.push(item)
      else groups.push({ chapter: ex.chapter, items: [item] })
    }
    return groups
  }, [person])

  const visTl = tlExpanded ? tlGrouped : tlGrouped.slice(0, 3)
  const tlCount = person?.experiences?.length ?? 0
  const relCount = person?.relations?.length ?? 0
  const statsMap = (profile?.stats ?? {}) as Record<string, number>
  const stats = Object.entries(statsMap)
  const personTabs = isPerson
  const aliases = isPerson ? (person?.aliases ?? []) : []
  /**
   * 头部数据条。原先这里是一行纯文本（「出场 29 章 · 首现第 1 章」），读完就忘；
   * 改成数字 + 小标签：既给规模预期，也是弹窗里唯一一处视觉锚点。
   * 空值不占位 —— 不渲染「0 条」这种对作者无信息的项。
   */
  const statBar: { v: number; l: string }[] = isPerson
    ? ([
        [statsMap.chapter_count, "出场章"],
        [statsMap.first_chapter, "首现"],
        [relCount, "关系"],
        [tlCount, "经历"],
        [uniqueItems.length, "物品"],
      ] as [number | undefined, string][])
        .filter(([v]) => !!v)
        .map(([v, l]) => ({ v: v as number, l }))
    : stats.map(([k, v]) => ({ v, l: statLabel(k) }))

  /** 常驻关系条：只放前 5 段（按「谁与我关系最深」——出场章数多的优先，与关系列表同序）。 */
  const topRelations = isPerson
    ? [...(person?.relations ?? [])]
        .sort((a, b) => {
          const ca = a.stages?.flatMap((s) => s.chapters ?? []).length ?? 0
          const cb = b.stages?.flatMap((s) => s.chapters ?? []).length ?? 0
          return cb - ca
        })
        .slice(0, 5)
    : []

  /** 首屏「最近经历」：按章倒序取 3 条 —— 作者打开一个角色，最想知道的是他最近干了什么。 */
  const recentXp = useMemo(
    () => [...(person?.experiences ?? [])].sort((a, b) => b.chapter - a.chapter).slice(0, 3),
    [person],
  )
  /** 外貌：默认只显示最新一条。它是「一眼概括」型信息，演变史留给校对时展开。 */
  const apList = person?.appearances ?? []
  const shownAp = apExpanded ? apList : apList.slice(-1)

  // ── 非人物档案：后端早已备好关系数据（到访者/层级/事件/流转），此前前端一个都没接 ──
  const nonPerson = profile && !isPerson ? (profile as LocationProfile | ItemProfile | OrgProfile) : null

  return (
    <AppModal onClose={onClose} variant="drawer" className="pm-modal popup-entity" ariaLabel={`${TYPE_LABEL[currentType]} · ${current}`}>
        {/* 头部 */}
        <div className="pm-head">
          <div className="flex min-w-0 items-center gap-3">
            {current !== name && (
              <button className="pm-back" onClick={() => openEntity(name, type)} title="返回">
                <ChevronLeft size={16} />
              </button>
            )}
            <span className="pm-avatar" style={{ background: pickColor(current) }}>
              {(current || "?").slice(0, 1)}
            </span>
            <div className="min-w-0">
              <h2 className="pm-title">
                {current}
                {/* conflict：自动消歧与作者的人工判定漂移了 —— 一致性助手最该显眼的信号之一，
                    此前后端算好返回、前端一处都不渲染。这里只如实展示，不造走不通的跳转。 */}
                {profile?.conflict && (
                  <span className="pm-flag pm-flag-warn" title="自动消歧结果与你的人工修正冲突，建议复核（在「我的修正」里可撤销）">
                    待复核
                  </span>
                )}
                {!profile?.conflict && profile?.edit_status === "edited" && (
                  <span className="pm-flag" title="这条档案应用过你的别名修正">已修正</span>
                )}
              </h2>
              <span className="pm-sub">{TYPE_LABEL[currentType]}</span>
              {statBar.length > 0 && (
                <div className="pm-statbar">
                  {statBar.map((s) => (
                    <span key={s.l} className="s">
                      <b>{s.v}</b>
                      <span>{s.l}</span>
                    </span>
                  ))}
                </div>
              )}
              {aliases.length > 0 && (
                <div className="pm-alias-row">
                  {aliases.map((a) => (
                    <span key={a.name} className={`pm-alias${a.edited ? " pm-alias-edited" : ""}`} title={a.edited ? "你修正过的别名" : undefined}>
                      {a.name}
                    </span>
                  ))}
                </div>
              )}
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

        {/* 常驻关系条：关系是探索入口（点了直接切人），不该藏在 tab 里。
            地点档案早就把「到过这里的人」做成可点 chip 了，人物档案不该落后。 */}
        {personTabs && topRelations.length > 0 && (
          <div className="pm-rel-strip">
            <span className="lbl">关系</span>
            {topRelations.map((r) => {
              const label = REL_LABEL[r.category ?? "other"]
              const resolved = resolveRelationStage(r.stages)
              return (
                <button
                  key={r.other_person}
                  className="pm-rchip"
                  onClick={() => openEntity(r.other_person, "person")}
                  title={`${resolved.evolutionLabel} · ${r.other_person}`}
                >
                  <span className="d" style={{ background: label?.color ?? "#78716c" }} />
                  <span className="t">{resolved.currentType}</span>
                  <b>{r.other_person}</b>
                </button>
              )
            })}
            {relCount > topRelations.length && (
              <button className="pm-rchip pm-rchip-more" onClick={() => setTab("rel")}>
                其余 {relCount - topRelations.length} 段 →
              </button>
            )}
          </div>
        )}

        {/* Tab 条（仅人物；地点/物品/组织单页） */}
        {personTabs && (
          <div className="pm-tabs" role="tablist">
            <button role="tab" aria-selected={tab === "bio"} className={`pm-tab ${tab === "bio" ? "on" : ""}`} onClick={() => setTab("bio")}>
              <User size={13} /> 档案
            </button>
            <button role="tab" aria-selected={tab === "rel"} className={`pm-tab ${tab === "rel" ? "on" : ""}`} onClick={() => setTab("rel")}>
              <GitFork size={13} /> 关系 <span className="cnt">{relCount}</span>
            </button>
            <button role="tab" aria-selected={tab === "tl"} className={`pm-tab ${tab === "tl" ? "on" : ""}`} onClick={() => setTab("tl")}>
              <History size={13} /> 时间线 <span className="cnt">{tlCount}</span>
            </button>
            {/* 原「数据」tab 拆解：物品归并去重后作为独立内容 tab。 */}
            <button role="tab" aria-selected={tab === "items"} className={`pm-tab ${tab === "items" ? "on" : ""}`} onClick={() => setTab("items")}>
              <Package size={13} /> 物品 <span className="cnt">{uniqueItems.length}</span>
            </button>
          </div>
        )}

        <div className="pm-body">
          {loading && <div className="pm-state">正在读取档案…</div>}
          {error && <div className="pm-state pm-err">{error}</div>}
          {conceptDetail && !loading && isConcept && (
            <div className="pm-stack">
              <section className="pm-sec">
                <h3 className="pm-sec-t">
                  概念设定 <span className="pm-sec-n">{conceptDetail.category || "设定规则"}{conceptDetail.first_chapter ? ` · 首现第 ${conceptDetail.first_chapter} 章` : ""}</span>
                </h3>
                <p className="text-[13px] leading-relaxed text-[var(--c-text)]">
                  {conceptDetail.definition || "暂无详细定义"}
                </p>
              </section>
              {conceptDetail.excerpts && conceptDetail.excerpts.length > 0 && (
                <section className="pm-sec">
                  <h3 className="pm-sec-t">章节描写摘录 <span className="pm-sec-n">{conceptDetail.excerpts.length} 条</span></h3>
                  {conceptDetail.excerpts.map((ex, idx) => (
                    <div key={`${ex.chapter}-${idx}`} className="pm-xp">
                      <span className="ch">{chLabel(ex.chapter) || "设定"}</span>
                      <div className="bd"><p className="tx">{ex.text}</p></div>
                    </div>
                  ))}
                </section>
              )}
              {((conceptDetail.related_concepts?.length ?? 0) > 0 || (conceptDetail.related_entities?.length ?? 0) > 0) && (
                <section className="pm-sec">
                  <h3 className="pm-sec-t">关联词条与人物</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {conceptDetail.related_concepts?.map((rc) => (
                      <button
                        key={rc}
                        type="button"
                        onClick={() => openEntity(rc, "concept")}
                        className="pm-rchip"
                      >
                        <span className="t">概念</span>
                        <b>{rc}</b>
                      </button>
                    ))}
                    {conceptDetail.related_entities?.map((re) => (
                      <button
                        key={re.name}
                        type="button"
                        onClick={() => openEntity(re.name, (re.type as EntityType) || "person")}
                        className="pm-rchip"
                      >
                        <span className="t">人物</span>
                        <b>{re.name}</b>
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </div>
          )}
          {profile && !loading && (
            <>
              {isPerson ? (
                <>
                  {/* 档案 Tab —— 首屏先答「他最近干了什么」，外貌是校对素材、放最后。
                      此前这块只装外貌 + 能力（这本能力 0 条），于是首屏 = 6 行外貌流水。 */}
                  {tab === "bio" && (
                    <div className="pm-stack">
                      {recentXp.length > 0 && (
                        <section className="pm-sec">
                          <h3 className="pm-sec-t">
                            最近经历 <span className="pm-sec-n">共 {tlCount} 条</span>
                          </h3>
                          {recentXp.map((ex, i) => (
                            <div key={i} className="pm-xp">
                              {/* 相邻同章的章号只显示一次（最近 3 条常落在同一章） */}
                              <span className="ch">
                                {i > 0 && recentXp[i - 1].chapter === ex.chapter ? "" : chLabel(ex.chapter)}
                              </span>
                              <div className="bd">
                                <p className="tx">{ex.summary}</p>
                                {ex.location && (
                                  <button
                                    className="loc"
                                    onClick={() => openEntity(ex.location as string, "location")}
                                    title={`打开「${ex.location}」的地点档案`}
                                  >
                                    <MapPin size={10} /> {ex.location}
                                  </button>
                                )}
                              </div>
                            </div>
                          ))}
                          {tlCount > recentXp.length && (
                            <div className="pm-fold-foot">
                              <button onClick={() => setTab("tl")}>看全部 {tlCount} 条 →</button>
                              <button onClick={() => gotoSurface("timeline")}>查看人物经历</button>
                            </div>
                          )}
                        </section>
                      )}
                      {person!.abilities.length > 0 && (
                        <section className="pm-sec">
                          <h3 className="pm-sec-t">
                            能力 <span className="pm-sec-n">{person!.abilities.length} 条</span>
                          </h3>
                          {Object.entries(
                            person!.abilities.reduce<Record<string, PersonProfile["abilities"]>>((m, ab) => {
                              ;(m[ab.dimension ?? "能力"] ??= []).push(ab)
                              return m
                            }, {}),
                          ).map(([dim, list]) => (
                            <div key={dim} className="pm-xp">
                              <span className="ch">{dim}</span>
                              <div className="bd">
                                <p className="tx">
                                  {list.map((ab, i) => (
                                    <span key={i}>
                                      <b>{ab.name}</b>：{ab.description}
                                      {i < list.length - 1 ? <br /> : null}
                                    </span>
                                  ))}
                                </p>
                              </div>
                            </div>
                          ))}
                        </section>
                      )}
                      {apList.length > 0 && (
                        <section className="pm-sec">
                          <h3 className="pm-sec-t">
                            外貌特征 <span className="pm-sec-n">{apList.length} 次记载</span>
                          </h3>
                          {shownAp.map((ap, i) => (
                            <div key={i} className="pm-xp">
                              <span className="ch">{chLabel(ap.chapters?.[0])}</span>
                              <div className="bd">
                                <p className="tx">{ap.description}</p>
                              </div>
                            </div>
                          ))}
                          {apList.length > 1 && (
                            <div className="pm-fold-foot">
                              <button onClick={() => setApExpanded((v) => !v)}>
                                {apExpanded ? "收起（只留最新）▴" : `展开其余 ${apList.length - 1} 次记载 ▾`}
                              </button>
                              <span className="pm-hint">最新一条通常是写作要用的，历史留给校对</span>
                            </div>
                          )}
                        </section>
                      )}
                      {recentXp.length === 0 && person!.abilities.length === 0 && apList.length === 0 && (
                        <p className="pm-empty">这条档案还没有抽到经历、能力或外貌记载（正文里可能没写到，也可能还没跑分析）</p>
                      )}
                    </div>
                  )}

                  {/* 关系 Tab */}
                  {tab === "rel" && (
                    <div className="pm-grid2">
                      <section className="pm-sec">
                        <h3 className="pm-sec-t">关系图 <span className="pm-sec-n">点击节点切人</span></h3>
                        {/* 用与人物工作台同一套 react-force-graph-2d 渲染。原先这里是第三套
                            手绘 SVG（固定圆环、位置写死、点节点只能整图重画）。 */}
                        <EntityRelationGraph
                          center={current}
                          nodes={relNodes.map((r) => ({ name: r.name, type: r.type, color: r.color }))}
                          height={330}
                          onOpen={(n) => openEntity(n, "person")}
                        />
                        {/* 原「展开全部关系（N）」按钮删除：把 18 个节点塞进 400px 的小图只会糊成一团，
                            要看全景有「在全书关系图定位此人」这条正路。 */}
                        <div className="pm-graph-more">
                          <button onClick={() => gotoSurface("graph")}>
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <Network size={11} /> 在全书关系图看这 {relCount} 段关系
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
                                const resolved = resolveRelationStage(r.stages)
                                const spanText = formatChapterSpan(resolved.firstChapter, resolved.lastChapter)
                                const state = classifyRelationState(r.stages)
                                const style = RELATION_STATE_STYLES[state]
                                const isOpen = evidenceOpen.includes(r.other_person)
                                return (
                                  <div key={r.other_person} className="pm-rel-wrap">
                                    {/* 「查看证据」与档案按钮同行并列，避免嵌套 button */}
                                    <div className="pm-rel-row">
                                      <button className="pm-rel" onClick={() => openEntity(r.other_person, "person")}>
                                        <span className="pm-rel-n" style={{ color: label.color }}>
                                          {r.other_person}
                                        </span>
                                        <span className="pm-rel-t">
                                          — {resolved.evolutionLabel}
                                          {spanText ? ` · ${spanText}` : ""}
                                        </span>
                                        {state && style && (
                                          <span className="pm-rel-state" style={{ background: style.bg, color: style.color }}>
                                            {style.text}
                                          </span>
                                        )}
                                      </button>
                                      {resolved.latestEvidence && (
                                        <button
                                          className="pm-rel-ev"
                                          onClick={() =>
                                            setEvidenceOpen((prev) =>
                                              prev.includes(r.other_person)
                                                ? prev.filter((n) => n !== r.other_person)
                                                : [...prev, r.other_person],
                                            )
                                          }
                                        >
                                          {isOpen ? "收起 ▴" : "证据 ›"}
                                        </button>
                                      )}
                                    </div>
                                    {resolved.latestEvidence && isOpen && (
                                      <div className="pm-rel-proof">{resolved.latestEvidence}</div>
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
                                  {/* 章号已由分组头给出，条目里不再重复第二遍 */}
                                  <span className="pm-tl-type">{it.type}</span>
                                  {it.location && (
                                    <button
                                      className="loc"
                                      onClick={() => openEntity(it.location as string, "location")}
                                      title={`打开「${it.location}」的地点档案`}
                                    >
                                      <MapPin size={10} /> {it.location}
                                    </button>
                                  )}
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
                              <History size={11} /> 查看人物经历
                            </span>
                          </button>
                        </div>
                      )}
                    </section>
                  )}

                  {/* 物品 Tab —— 方向 A 归并重构：同名跨章物品自动合并成高密度卡片，保留原始流水切换。 */}
                  {tab === "items" && (
                    <section className="pm-sec">
                      <h3 className="pm-sec-t">
                        随身与关联物品
                        <span className="pm-sec-n">
                          {uniqueItems.length > 0
                            ? `${uniqueItems.length} 件去重物品 · 累计 ${person!.items.length} 条记载`
                            : "0 条"}
                        </span>
                      </h3>
                      {uniqueItems.length === 0 ? (
                        <p className="pm-empty">这条档案还没有抽到与人相关的物品记载</p>
                      ) : !itemsRawMode ? (
                        <div className="pm-item-grid">
                          {(itemsExpanded ? uniqueItems : uniqueItems.slice(0, 12)).map((it) => {
                            const span = formatChapterSpan(it.firstChapter, it.lastChapter)
                            return (
                              <button
                                key={it.item_name}
                                type="button"
                                className="pm-item-card"
                                onClick={() => openEntity(it.item_name, "item")}
                                title={`点击查看「${it.item_name}」的流转档案`}
                              >
                                <div className="pm-item-card-top">
                                  <strong className="pm-item-name">{it.item_name}</strong>
                                  {it.count > 1 && <span className="pm-item-count">×{it.count}</span>}
                                </div>
                                <div className="pm-item-meta">
                                  <span className="pm-item-type">{it.item_type}</span>
                                  {span && <span className="pm-dim">{span}</span>}
                                </div>
                                {(it.latestDescription || it.latestAction) && (
                                  <p className="pm-item-desc">{it.latestDescription || it.latestAction}</p>
                                )}
                              </button>
                            )
                          })}
                        </div>
                      ) : (
                        (itemsExpanded ? person!.items : person!.items.slice(0, 10)).map((it, i) => (
                          <div key={i} className="pm-xp">
                            <span className="ch">{chLabel(it.chapter)}</span>
                            <div className="bd">
                              <p className="tx">
                                <b>{it.item_name}</b>
                                {it.item_type ? <span className="pm-dim"> · {it.item_type}</span> : null}
                                {it.description ? `：${it.description}` : ""}
                              </p>
                            </div>
                          </div>
                        ))
                      )}
                      {uniqueItems.length > 0 && (
                        <div className="pm-fold-foot">
                          {(!itemsRawMode ? uniqueItems.length > 12 : person!.items.length > 10) && (
                            <button type="button" onClick={() => setItemsExpanded((v) => !v)}>
                              {itemsExpanded
                                ? "收起 ▴"
                                : `展开其余 ${(!itemsRawMode ? uniqueItems.length - 12 : person!.items.length - 10)} 项 ▾`}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setItemsRawMode((v) => !v)
                              setItemsExpanded(false)
                            }}
                          >
                            {itemsRawMode
                              ? `切回按物品归并 (${uniqueItems.length} 件)`
                              : `查看按章原始记录 (${person!.items.length} 条)`}
                          </button>
                        </div>
                      )}
                    </section>
                  )}
                </>
              ) : nonPerson ? (
                /* ── 地点/物品/组织：接后端真实关系数据（层级 / 到访者 / 事件 / 流转） ── */
                <NonPersonProfile key={current} profile={nonPerson} onOpen={openEntity} entries={entries} />
              ) : null}
            </>
          )}
        </div>
    </AppModal>
  )
}

/** 到访者的章号 chip 上限：左侧已写明总章数，这里只做「哪几章」的快速印象。 */
const CHAPTER_CHIP_CAP = 6

function chapterChips(chapters: number[] = []) {
  const shown = chapters.slice(0, CHAPTER_CHIP_CAP)
  return (
    <>
      {shown.map((c, i) => (
        <span key={`${c}-${i}`} className="pm-ch">
          {c}
        </span>
      ))}
      {chapters.length > shown.length && (
        <span className="pm-ch pm-ch-more">+{chapters.length - shown.length}</span>
      )}
    </>
  )
}

/**
 * 非人物档案（地点 / 物品 / 组织）。
 *
 * 2026-09-15：此前这里只渲染两样东西 —— 「描述」（后端根本不给地点描述，永远空）
 * 和「关联人物」（装的是百科条目堆料，还把自己列进去）。而真正的「关系」后端早就
 * 备好了：地点的 visitors（谁到过这里、哪些章、是不是居民）、children（下辖）、
 * events（这里发生过什么）；物品的 flow（谁 → 谁 · 哪一章）；组织的 member_events。
 * 作者点开一个地点只看到「暂无描述」，感知就是「关系没做」。这版按类型接上真数据。
 *
 * 不做的：不硬造描述（数据里没有就是没有），无数据的板块不渲染、不留空块。
 */
function NonPersonProfile({
  profile,
  onOpen,
  entries,
}: {
  profile: LocationProfile | ItemProfile | OrgProfile
  onOpen: (name: string, type: EntityModalTarget["type"]) => void
  entries: { name: string; category: string; definition: string }[]
}) {
  const [kidsExpanded, setKidsExpanded] = useState(false)
  const [visitorsExpanded, setVisitorsExpanded] = useState(false)
  const [eventsExpanded, setEventsExpanded] = useState(false)
  const [flowsExpanded, setFlowsExpanded] = useState(false)

  if (profile.type === "location") {
    const children = profile.children ?? []
    const siblings = profile.siblings ?? []
    const kids = kidsExpanded ? children : children.slice(0, 12)
    // 出场章数多的排前面：谁与这个地方关系最深，一眼可见
    const visitors = [...(profile.visitors ?? [])].sort(
      (a, b) => (b.chapters?.length ?? 0) - (a.chapters?.length ?? 0),
    )
    const shownVisitors = visitorsExpanded ? visitors : visitors.slice(0, 5)
    const events = [...(profile.events ?? [])].sort((a, b) => a.chapter - b.chapter)
    const shownEvents = eventsExpanded ? events : events.slice(0, 6)
    const residentCount = visitors.filter((v) => v.is_resident).length

    return (
      <>
        {profile.descriptions?.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">描述</h3>
            {profile.descriptions.map((d, i) => (
              <div key={i} className="pm-ap">
                <span className="pm-ch">{chLabel(d.chapter)}</span>
                <p>{d.description}</p>
              </div>
            ))}
          </section>
        )}

        {(profile.parent || children.length > 0 || siblings.length > 0) && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">
              层级
              <span className="pm-sec-n">
                {profile.location_type || "地点"}
                {profile.parent ? ` · 上级 ${profile.parent}` : " · 顶层"}
              </span>
            </h3>
            {profile.parent && (
              <div className="pm-rowline pm-rowline-gap">
                <span className="pm-dim">上级</span>
                <button className="pm-loc-chip" onClick={() => onOpen(profile.parent!, "location")}>
                  {profile.parent}
                </button>
              </div>
            )}
            {children.length > 0 && (
              <div className="pm-rowline pm-rowline-gap">
                <span className="pm-dim">下辖 {children.length}</span>
                <div className="pm-chips">
                  {kids.map((c) => (
                    <button key={c} className="pm-loc-chip" onClick={() => onOpen(c, "location")}>
                      {c}
                    </button>
                  ))}
                  {children.length > kids.length && (
                    <button className="pm-loc-chip pm-loc-chip-more" onClick={() => setKidsExpanded(true)}>
                      +{children.length - kids.length}
                    </button>
                  )}
                  {kidsExpanded && children.length > 12 && (
                    <button className="pm-loc-chip pm-loc-chip-more" onClick={() => setKidsExpanded(false)}>
                      收起
                    </button>
                  )}
                </div>
              </div>
            )}
            {siblings.length > 0 && (
              <div className="pm-rowline pm-rowline-gap">
                <span className="pm-dim">同层 {siblings.length}</span>
                <div className="pm-chips">
                  {siblings.slice(0, 8).map((s) => (
                    <button key={s} className="pm-loc-chip" onClick={() => onOpen(s, "location")}>
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </section>
        )}

        {visitors.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">
              到过这里的人
              <span className="pm-sec-n">
                居民 {residentCount} · 到访 {visitors.length - residentCount}
              </span>
            </h3>
            {shownVisitors.map((v) => (
              <div key={v.name} className="pm-rowline pm-rowline-row">
                <button className="pm-name-btn" onClick={() => onOpen(v.name, "person")}>
                  {v.name}
                </button>
                <span className={`pm-badge ${v.is_resident ? "pm-badge-res" : "pm-badge-vis"}`}>
                  {v.is_resident ? "居民" : "到访"}
                </span>
                <span className="pm-dim">{v.chapters?.length ?? 0} 章</span>
                <div className="pm-chips">{chapterChips(v.chapters)}</div>
              </div>
            ))}
            {visitors.length > shownVisitors.length && (
              <div className="pm-loadmore">
                <button onClick={() => setVisitorsExpanded(true)}>
                  展开全部（{visitors.length}）▾
                </button>
              </div>
            )}
            {visitorsExpanded && visitors.length > 5 && (
              <div className="pm-loadmore">
                <button onClick={() => setVisitorsExpanded(false)}>收起（回到前 5）▴</button>
              </div>
            )}
          </section>
        )}

        {events.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">
              发生过的事
              <span className="pm-sec-n">{events.length} 条 · 按章</span>
            </h3>
            {shownEvents.map((ev, i) => (
              <div key={`${ev.chapter}-${i}`} className="pm-ap">
                <span className="pm-ch">{chLabel(ev.chapter)}</span>
                <p>
                  {ev.type && <span className="pm-tl-type">{ev.type}</span>}
                  {ev.summary}
                </p>
              </div>
            ))}
            {events.length > shownEvents.length && (
              <div className="pm-loadmore">
                <button onClick={() => setEventsExpanded(true)}>展开全部（{events.length}）▾</button>
              </div>
            )}
            {eventsExpanded && events.length > 6 && (
              <div className="pm-loadmore">
                <button onClick={() => setEventsExpanded(false)}>收起（回到前 6）▴</button>
              </div>
            )}
          </section>
        )}

        {visitors.length === 0 && events.length === 0 && children.length === 0 && (
          <p className="pm-empty">
            这个地点还没有抽到层级、到访者或事件（正文里可能没写到，也可能还没跑分析）
          </p>
        )}
      </>
    )
  }

  if (profile.type === "item") {
    const flows = [...(profile.flow ?? [])].sort((a, b) => a.chapter - b.chapter)
    const shownFlows = flowsExpanded ? flows : flows.slice(0, 8)
    const related = profile.related_items ?? []
    return (
      <>
        {flows.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">
              流转
              <span className="pm-sec-n">{profile.item_type || "物品"} · 谁 → 谁 · 哪一章</span>
            </h3>
            {shownFlows.map((f, i) => (
              <div key={`${f.chapter}-${i}`} className="pm-ap">
                <span className="pm-ch">{chLabel(f.chapter)}</span>
                <div className="pm-flow-body">
                  <div className="pm-flow">
                    <span className="pm-ref">{f.actor || "?"}</span>
                    {f.recipient && (
                      <>
                        <span className="pm-arrow">→</span>
                        <span className="pm-ref">{f.recipient}</span>
                      </>
                    )}
                    {f.action && <span className="pm-tl-type">{f.action}</span>}
                  </div>
                  {f.description && <p>{f.description}</p>}
                </div>
              </div>
            ))}
            {flows.length > shownFlows.length && (
              <div className="pm-loadmore">
                <button onClick={() => setFlowsExpanded(true)}>展开全部（{flows.length}）▾</button>
              </div>
            )}
            {flowsExpanded && flows.length > 8 && (
              <div className="pm-loadmore">
                <button onClick={() => setFlowsExpanded(false)}>收起（回到前 8）▴</button>
              </div>
            )}
          </section>
        )}

        {related.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">
              关联物品
              <span className="pm-sec-n">同一场景出现</span>
            </h3>
            <div className="pm-chips">
              {related.map((r) => (
                <button key={r} className="pm-loc-chip" onClick={() => onOpen(r, "item")}>
                  {r}
                </button>
              ))}
            </div>
          </section>
        )}

        {entries.length > 0 && (
          <section className="pm-sec">
            <h3 className="pm-sec-t">相关条目</h3>
            {entries.slice(0, 4).map((e) => (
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

        {flows.length === 0 && related.length === 0 && (
          <p className="pm-empty">
            这件物品还没有抽到流转或关联物品（只在章节里被提到过，没有经手记录）
          </p>
        )}
      </>
    )
  }

  const memberEvents = [...(profile.member_events ?? [])].sort((a, b) => a.chapter - b.chapter)
  const orgRelations = profile.org_relations ?? []
  return (
    <>
      {memberEvents.length > 0 && (
        <section className="pm-sec">
          <h3 className="pm-sec-t">
            成员变动
            <span className="pm-sec-n">{profile.org_type || "组织"} · {memberEvents.length} 条</span>
          </h3>
          {memberEvents.slice(0, 8).map((m, i) => (
            <div key={`${m.chapter}-${i}`} className="pm-ap">
              <span className="pm-ch">{chLabel(m.chapter)}</span>
              <p>
                <button className="pm-name-btn pm-name-btn-inline" onClick={() => onOpen(m.member, "person")}>
                  {m.member}
                </button>
                {m.role ? `（${m.role}）` : ""}
                {m.action ? ` ${m.action}` : ""}
                {m.description ? `：${m.description}` : ""}
              </p>
            </div>
          ))}
        </section>
      )}

      {orgRelations.length > 0 && (
        <section className="pm-sec">
          <h3 className="pm-sec-t">组织关系</h3>
          {orgRelations.slice(0, 8).map((r, i) => (
            <div key={`${r.chapter}-${i}`} className="pm-ap">
              <span className="pm-ch">{chLabel(r.chapter)}</span>
              <p>
                <b>{r.other_org}</b>：{r.relation_type}
              </p>
            </div>
          ))}
        </section>
      )}

      {entries.length > 0 && (
        <section className="pm-sec">
          <h3 className="pm-sec-t">相关条目</h3>
          {entries.slice(0, 4).map((e) => (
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

      {memberEvents.length === 0 && orgRelations.length === 0 && (
        <p className="pm-empty">这个组织还没有抽到成员变动或组织关系</p>
      )}
    </>
  )
}
