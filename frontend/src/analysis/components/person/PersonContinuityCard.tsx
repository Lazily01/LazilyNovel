import {
  BookOpen,
  ChevronRight,
  Clock3,
  FileText,
  Link2,
  Loader2,
  Network,
  Package,
  Pencil,
  Quote,
  Sparkles,
  UserRound,
  X,
} from "lucide-react"
import { useRef, useState } from "react"
import type { CSSProperties } from "react"
import { Dialog as DialogPrimitive } from "radix-ui"
import type { PersonSummary } from "../../api/client"
import type { PersonProfile } from "../../api/types"
import { resolveRelationStage, summarizePersonItems } from "../../lib/personUtils"
import "./person-continuity-card.css"

interface Props {
  name: string | null
  summary: PersonSummary | null
  profile: PersonProfile | null
  loading: boolean
  onSelectPerson: (name: string) => void
  onOpenTimeline: () => void
  onOpenGraph?: () => void
  onOpenItem?: (itemName: string) => void
  onOpenEvidence?: () => void
  /** 正式工作台去掉“预览”标记，并允许打开作者设定编辑。 */
  live?: boolean
  compact?: boolean
  onEdit?: () => void
}

interface ProfileField {
  label: string
  value: string
  fromPlanning?: boolean
}

const ROLE_LABELS: Record<PersonSummary["role"], string> = {
  main: "主角",
  major: "重要",
  minor: "配角",
}

const FUNCTION_LABELS = new Set(["作用", "身份", "成长弧线", "行为驱动"])

/**
 * 解析“核心恐惧：…；内心渴望：…；说话节奏：…”键值对。
 */
function parseProfileFields(description: string, fromPlanning = false): ProfileField[] {
  const normalized = description.trim()
  if (!normalized) return []

  const fields: ProfileField[] = []
  for (const raw of normalized.split(/[；;\n]+/)) {
    const segment = raw.trim().replace(/[。；;]+$/, "")
    if (!segment) continue
    const splitAt = segment.indexOf("：")
    if (splitAt <= 0 || splitAt > 16) continue
    const label = segment.slice(0, splitAt).trim()
    const value = segment.slice(splitAt + 1).trim()
    if (label && value) fields.push({ label, value, fromPlanning })
  }
  return fields
}

function chapterSpan(chapters: number[]): string {
  const textChapters = chapters.filter((chapter) => chapter > 0)
  if (textChapters.length === 0) return "设定关系"
  const first = Math.min(...textChapters)
  const last = Math.max(...textChapters)
  return first === last ? `第 ${first} 章` : `第 ${first}–${last} 章`
}

function plannedPhase(summary: string): string {
  const match = summary.match(/【([^】]+)】/)
  return match?.[1] ?? "规划节点"
}

export function PersonContinuityCard({
  name,
  summary,
  profile,
  loading,
  onSelectPerson,
  onOpenTimeline,
  onOpenGraph,
  onOpenItem,
  onOpenEvidence,
  live = false,
  compact = false,
  onEdit,
}: Props) {
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerDragging, setDrawerDragging] = useState(false)
  const [drawerSettling, setDrawerSettling] = useState(false)
  const [drawerDragY, setDrawerDragY] = useState(0)
  const drawerDragStart = useRef<number | null>(null)

  const openDrawer = () => {
    setDrawerDragY(0)
    setDrawerDragging(false)
    setDrawerSettling(false)
    setDrawerOpen(true)
  }

  const finishDrawerDrag = () => {
    if (drawerDragStart.current === null) return
    drawerDragStart.current = null
    setDrawerDragging(false)

    if (drawerDragY > 86) {
      setDrawerOpen(false)
      return
    }

    if (drawerDragY < 3) {
      setDrawerDragY(0)
      return
    }

    setDrawerSettling(true)
    requestAnimationFrame(() => setDrawerDragY(0))
  }

  if (!name) {
    return (
      <div className="pc-empty">
        <UserRound size={24} />
        <p>从左侧名册选择一位人物，这里会展开角色档案。</p>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="pc-loading">
        <Loader2 size={18} className="animate-spin" />
        正在整理角色档案…
      </div>
    )
  }

  // ── 合并第 0 章规划设定字段 + summary.description + 正文外观描写（不覆盖丢失规划层！） ──
  const appearances = profile?.appearances ?? []
  const planningApps = appearances.filter((item) => item.chapters.length === 0 || item.chapters.includes(0))
  const textApps = appearances.filter((item) => item.chapters.some((chapter) => chapter > 0))

  const allFieldsMap = new Map<string, ProfileField>()
  const pushFields = (raw: string, fromPlanning: boolean) => {
    for (const f of parseProfileFields(raw, fromPlanning)) {
      if (!allFieldsMap.has(f.label)) {
        allFieldsMap.set(f.label, f)
      }
    }
  }
  for (const ap of planningApps) pushFields(ap.description, true)
  if (summary?.description) pushFields(summary.description, true)
  for (const ap of textApps) pushFields(ap.description, false)

  const fields = Array.from(allFieldsMap.values())
  const hasPlanningFields = fields.some((f) => f.fromPlanning)
  const roleFields = fields.filter((f) => FUNCTION_LABELS.has(f.label))
  const settingFields = fields.filter((f) => !FUNCTION_LABELS.has(f.label))
  const storyFunction =
    roleFields.find((f) => f.label === "作用")?.value
    || roleFields.find((f) => f.label === "成长弧线")?.value
    || roleFields.find((f) => f.label === "行为驱动")?.value
    || roleFields.find((f) => f.label === "身份")?.value
    || ""

  // 正文最新状态与出场写照（过滤纯键值对设定句）
  const liveSnapshot = [...textApps]
    .sort((a, b) => Math.max(...b.chapters) - Math.max(...a.chapters))
    .find((ap) => parseProfileFields(ap.description).length === 0 && ap.description.trim().length > 0)
  const liveSnapshotCh = liveSnapshot ? Math.max(...liveSnapshot.chapters.filter((c) => c > 0)) : 0

  const relations = profile?.relations ?? []
  const experiences = profile?.experiences ?? []
  const plannedExperiences = experiences.filter((item) => item.chapter <= 0)
  const textExperiences = [...experiences.filter((item) => item.chapter > 0)].sort((a, b) => b.chapter - a.chapter)
  const latestExperiences = textExperiences.length > 0 ? textExperiences : plannedExperiences

  // 随身与关键物品去重聚合（复用共享 personUtils，与侧栏弹窗一致）
  const uniqueItems = summarizePersonItems(profile?.items)
  const abilities = profile?.abilities ?? []

  const textChapterCount = summary?.chapter_count ?? 0
  const isPlanned = textChapterCount === 0
  const relationEvidenceCount = relations.reduce((count, relation) =>
    count + relation.stages.filter((stage) => (stage.evidence || stage.evidences?.[0] || "").trim()).length, 0)
  const textEvidenceCount = textExperiences.length + relationEvidenceCount
  const totalEvidenceTriggerCount = textEvidenceCount + plannedExperiences.length + uniqueItems.length

  const relationEvidenceRows = relations.flatMap((relation) =>
    relation.stages.flatMap((stage, index) => {
      const evidence = stage.evidence || stage.evidences?.[0] || ""
      if (!evidence) return []
      return [{
        key: `${relation.other_person}-${index}`,
        person: relation.other_person,
        relationType: stage.relation_type || "关联",
        chapters: stage.chapters,
        evidence,
      }]
    }),
  )

  const handleOpenEvidencePeek = () => {
    if (onOpenEvidence) onOpenEvidence()
    else openDrawer()
  }

  return (
    <article className={`pc-card${compact ? " pc-card--compact" : ""}`} key={name}>
      <header className="pc-identity">
        <div className="pc-identity-copy">
          <div className="pc-name-row">
            <h2>{name}</h2>
            {summary && <span className="pc-badge core">{ROLE_LABELS[summary.role]}</span>}
            {!live && <span className="pc-badge preview">预览</span>}
          </div>
          {((profile?.aliases.length ?? 0) > 0 || roleFields.length > 0) && (
            <p className="pc-alias-line">
              {(profile?.aliases.length ?? 0) > 0 && `别名：${profile!.aliases.map((alias) => alias.name).join("、")}`}
              {(profile?.aliases.length ?? 0) > 0 && roleFields.length > 0 && <span className="pc-dot" />}
              {roleFields.filter((f) => f.label === "身份").map((f) => f.value).join(" · ")}
            </p>
          )}
          <div className="pc-meta-row">
            <span>
              {isPlanned
                ? "书库记忆 · 尚未正面出场"
                : `第 ${summary?.first_chapter || 1}–${summary?.last_chapter || textChapterCount} 章出场（共 ${textChapterCount} 章）`}
            </span>
            <span>关系 {summary?.relation_count ?? relations.length} 人</span>
            {(summary?.foreshadow_count ?? 0) > 0 && <span>伏笔 {summary?.foreshadow_count} 条</span>}
          </div>
        </div>
        <div className="pc-identity-actions">
          {onEdit && (
            <button className="pc-timeline-button" type="button" onClick={onEdit}>
              <Pencil size={13} />
              编辑设定
            </button>
          )}
          {onOpenGraph && (
            <button className="pc-timeline-button" type="button" onClick={onOpenGraph}>
              <Network size={13} />
              在关系图谱查看
            </button>
          )}
          <button className="pc-timeline-button" type="button" onClick={handleOpenEvidencePeek}>
            <FileText size={13} />
            全部原文证据 ({totalEvidenceTriggerCount})
          </button>
        </div>
      </header>

      <div className="pc-grid">
        <div className="pc-main-column">
          {storyFunction && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3><BookOpen size={16} />故事定位</h3>
              </div>
              <blockquote className="pc-thesis">
                <Quote size={16} />
                <p>{storyFunction}</p>
              </blockquote>
            </section>
          )}

          {settingFields.length > 0 && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3><UserRound size={16} />核心设定与说话习惯</h3>
                {hasPlanningFields && <span className="pc-source-tag">已同步规划设定</span>}
              </div>
              <div className="pc-core-grid">
                {settingFields.map((field) => (
                  <div className="pc-core-item" key={field.label}>
                    <span>{field.label}</span>
                    <p>{field.value}</p>
                  </div>
                ))}
              </div>
            </section>
          )}

          {latestExperiences.length > 0 && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3><Clock3 size={16} />近期经历轨迹</h3>
                <span className="pc-source-tag">共 {latestExperiences.length} 段</span>
              </div>
              <div className="pc-exp-list">
                {latestExperiences.slice(0, 5).map((exp, idx) => (
                  <div className="pc-exp-row" key={`${exp.chapter}-${idx}`}>
                    <span className="pc-exp-ch">
                      {exp.chapter > 0 ? `第 ${exp.chapter} 章` : plannedPhase(exp.summary)}
                    </span>
                    <div className="pc-exp-text">
                      {exp.chapter > 0 ? exp.summary : exp.summary.replace(/【[^】]+】/, "")}
                      {exp.location && <span className="pc-exp-loc">{exp.location}</span>}
                    </div>
                  </div>
                ))}
              </div>
              {experiences.length > 5 && (
                <button
                  type="button"
                  className="pc-evidence-link"
                  onClick={onOpenTimeline}
                >
                  查看全部 {experiences.length} 段经历与时间线 <ChevronRight size={13} />
                </button>
              )}
            </section>
          )}

          {uniqueItems.length > 0 && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3><Package size={16} />随身与关键物品</h3>
                <span className="pc-source-tag">{uniqueItems.length} 件</span>
              </div>
              <div className="pc-chip-list">
                {uniqueItems.map((it) => (
                  <button
                    key={it.item_name}
                    type="button"
                    className="pc-item-chip"
                    onClick={() => (onOpenItem ? onOpenItem(it.item_name) : handleOpenEvidencePeek())}
                  >
                    <strong>{it.item_name}</strong>
                    {it.count > 1 && <small className="tabular-nums">×{it.count}</small>}
                    {(it.latestAction || it.lastChapter > 0) && (
                      <small>{it.latestAction ? it.latestAction.slice(0, 24) : `第 ${it.lastChapter} 章`}</small>
                    )}
                  </button>
                ))}
              </div>
            </section>
          )}

          {abilities.length > 0 && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3><Sparkles size={16} />能力与特长</h3>
                <span className="pc-source-tag">{abilities.length} 项</span>
              </div>
              <div className="pc-core-grid">
                {abilities.map((ab, idx) => (
                  <div className="pc-core-item" key={`${ab.name}-${idx}`}>
                    <span>{ab.dimension || "能力"}{ab.chapter > 0 ? ` · 第 ${ab.chapter} 章` : ""}</span>
                    <p><b>{ab.name}</b>{ab.description ? `：${ab.description}` : ""}</p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>

        <aside className="pc-side-column">
          {(liveSnapshot || (!storyFunction && plannedExperiences[0])) && (
            <section className="pc-section">
              <div className="pc-section-head">
                <h3>最新状态与出场写照</h3>
              </div>
              <div className="pc-snapshot-block">
                <div>{liveSnapshot ? liveSnapshot.description : plannedExperiences[0].summary.replace(/【[^】]+】/, "")}</div>
                {liveSnapshot && liveSnapshotCh > 0 && (
                  <small>来自第 {liveSnapshotCh} 章正文</small>
                )}
              </div>
            </section>
          )}

          <section className="pc-section">
            <div className="pc-section-head">
              <h3><Network size={16} />关键关系</h3>
              <span className="pc-source-tag">{relations.length} 人</span>
            </div>
            {relations.length > 0 ? (
              <div className="pc-relations">
                {relations.map((relation) => {
                  const resolved = resolveRelationStage(relation.stages)
                  const evidence = resolved.latestEvidence
                  return (
                    <button
                      key={relation.other_person}
                      type="button"
                      className="pc-relation-row"
                      onClick={() => onSelectPerson(relation.other_person)}
                    >
                      <span className="pc-relation-main">
                        <strong>{relation.other_person}</strong>
                        <span className="pc-relation-state">{resolved.currentType}</span>
                        <span className="pc-relation-span">{chapterSpan(resolved.allChapters)}</span>
                      </span>
                      {evidence && <span className="pc-relation-evidence">“{evidence}”</span>}
                    </button>
                  )
                })}
              </div>
            ) : (
              <p className="pc-section-empty">
                {isPlanned
                  ? "本书正文中尚未与其他人物产生直接互动连线，待写到相关剧情后自动补充。"
                  : "正文暂未抽取出直接双人关系连线。"}
              </p>
            )}
            <button
              type="button"
              className="pc-evidence-link"
              onClick={handleOpenEvidencePeek}
            >
              核对全部正文证据与别名编辑 <ChevronRight size={13} />
            </button>
          </section>
        </aside>
      </div>

      {/* 兜底抽屉：在无外部 Side Peek 时独立查看完整设定、关系原句与经历 */}
      <DialogPrimitive.Root
        open={drawerOpen}
        onOpenChange={(open) => {
          if (open) openDrawer()
          else {
            setDrawerOpen(false)
            setDrawerDragging(false)
            setDrawerSettling(false)
          }
        }}
      >
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="pc-drawer-overlay" />
          <DialogPrimitive.Content
            className={`pc-drawer-panel${drawerDragging ? " is-dragging" : ""}${drawerSettling ? " is-settling" : ""}`}
            style={{ "--pc-drag-y": `${drawerDragY}px` } as CSSProperties}
            onTransitionEnd={(event) => {
              if (event.currentTarget !== event.target || event.propertyName !== "transform") return
              if (!drawerSettling) return
              setDrawerSettling(false)
              setDrawerDragY(0)
            }}
          >
            <div
              className="pc-drawer-grab-zone"
              aria-hidden="true"
              onPointerDown={(event) => {
                drawerDragStart.current = event.clientY
                event.currentTarget.setPointerCapture(event.pointerId)
                setDrawerSettling(false)
                setDrawerDragging(true)
              }}
              onPointerMove={(event) => {
                if (drawerDragStart.current === null) return
                const offset = Math.max(0, Math.min(180, event.clientY - drawerDragStart.current))
                setDrawerDragY(offset)
              }}
              onPointerUp={(event) => {
                try {
                  event.currentTarget.releasePointerCapture(event.pointerId)
                } catch {
                  // Pointer capture may already be released.
                }
                finishDrawerDrag()
              }}
              onPointerCancel={finishDrawerDrag}
            >
              <span className="pc-drawer-grabber" />
            </div>
            <header className="pc-drawer-head">
              <div>
                <span className="pc-drawer-kicker">档案证据抽屉</span>
                <DialogPrimitive.Title className="pc-drawer-title">
                  {name} · 原文来源与轨迹
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="pc-drawer-sub">
                  只展开已提取的设定、关系原句和经历，区分规划设定与正文事实。
                </DialogPrimitive.Description>
              </div>
              <DialogPrimitive.Close className="pc-drawer-close" aria-label="收起档案抽屉">
                <X size={17} />
              </DialogPrimitive.Close>
            </header>

            <div className="pc-drawer-stats" aria-label="来源统计">
              <span><i className="author" />设定字段 {fields.length}</span>
              <span><i className="text" />正文证据 {textEvidenceCount}</span>
              <span><i className="plan" />规划经历 {plannedExperiences.length}</span>
              <span><i className="author" />关系原句 {relationEvidenceRows.length}</span>
            </div>

            <div className="pc-drawer-scroll">
              <div className="pc-drawer-grid">
                <section className="pc-drawer-section">
                  <div className="pc-drawer-section-head">
                    <h3><FileText size={15} />设定摘录</h3>
                    <span>{fields.length} 项</span>
                  </div>
                  {fields.length > 0 ? (
                    <div className="pc-drawer-fields">
                      {fields.map((field) => (
                        <div key={field.label}>
                          <span>{field.label}</span>
                          <p>{field.value}</p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="pc-drawer-empty">暂未记录拆分的设定字段。</p>
                  )}
                </section>

                <section className="pc-drawer-section">
                  <div className="pc-drawer-section-head">
                    <h3><Network size={15} />关系原句</h3>
                    <span>{relationEvidenceRows.length} 条</span>
                  </div>
                  {relationEvidenceRows.length > 0 ? (
                    <div className="pc-drawer-evidence-list">
                      {relationEvidenceRows.map((row) => (
                        <div className="pc-drawer-evidence" key={row.key}>
                          <div>
                            <strong>{row.person}</strong>
                            <span>{row.relationType}</span>
                            <small>{chapterSpan(row.chapters)}</small>
                          </div>
                          <p>“{row.evidence}”</p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="pc-drawer-empty">关系阶段里还没有保存原句。</p>
                  )}
                </section>

                <section className="pc-drawer-section">
                  <div className="pc-drawer-section-head">
                    <h3><Clock3 size={15} />经历轨迹</h3>
                    <span>{experiences.length} 段</span>
                  </div>
                  {experiences.length > 0 ? (
                    <div className="pc-drawer-timeline">
                      {experiences.map((experience, index) => (
                        <div key={`${experience.summary}-${index}`}>
                          <span className={experience.chapter > 0 ? "text" : "plan"} />
                          <div>
                            <small>
                              {experience.chapter > 0
                                ? `第 ${experience.chapter} 章`
                                : plannedPhase(experience.summary)}
                            </small>
                            <p>{experience.summary.replace(/【[^】]+】/, "")}</p>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="pc-drawer-empty">还没有可展示的经历节点。</p>
                  )}
                </section>

                <section className="pc-drawer-section pc-drawer-boundary">
                  <div className="pc-drawer-section-head">
                    <h3><Link2 size={15} />来源边界</h3>
                  </div>
                  <p>
                    {isPlanned
                      ? "这张档案目前只有作者设定与规划。正文证据保持为 0，写到正文后会自动补齐。"
                      : "正文事实与关系原句保留精确章节坐标，设定档来自规划层。"}
                  </p>
                </section>
              </div>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </article>
  )
}
