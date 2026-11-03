import {
  BookOpen,
  ChevronRight,
  Clock3,
  FileText,
  Link2,
  Loader2,
  MessageSquareText,
  Network,
  Pencil,
  Quote,
  UserRound,
  X,
} from "lucide-react"
import { useRef, useState } from "react"
import type { CSSProperties } from "react"
import { Dialog as DialogPrimitive } from "radix-ui"
import type { PersonSummary } from "../../api/client"
import type { PersonProfile } from "../../api/types"
import "./person-continuity-card.css"

interface Props {
  name: string | null
  summary: PersonSummary | null
  profile: PersonProfile | null
  loading: boolean
  onSelectPerson: (name: string) => void
  onOpenTimeline: () => void
  onOpenGraph?: () => void
  /** 正式工作台去掉“预览”标记，并允许打开作者设定编辑。 */
  live?: boolean
  compact?: boolean
  onEdit?: () => void
}

interface ProfileField {
  label: string
  value: string
}

const ROLE_LABELS: Record<PersonSummary["role"], string> = {
  main: "主角",
  major: "重要",
  minor: "配角",
}

const CORE_LABELS = new Set([
  "性格",
  "致命弱点",
  "动机",
  "核心恐惧",
  "内心渴望",
])

const VOICE_LABELS = new Set([
  "说话节奏",
  "小动作",
  "感知清单",
  "口头禅",
  "习惯",
  "轻蔑台词",
])

/**
 * 角色规划档案在 `description` 里以“性格：…；动机：…”保存。
 * 这里只把已有字段拆开呈现，不补造任何人物事实。
 */
function parseProfileFields(description: string): ProfileField[] {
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
    if (label && value) fields.push({ label, value })
  }
  return fields
}

function fieldsWithLabels(fields: ProfileField[], labels: Set<string>): ProfileField[] {
  return fields.filter((field) => labels.has(field.label))
}

function fieldValue(fields: ProfileField[], label: string): string {
  return fields.find((field) => field.label === label)?.value ?? ""
}

function chapterSpan(chapters: number[]): string {
  const textChapters = chapters.filter((chapter) => chapter > 0)
  if (textChapters.length === 0) return "设定关系"
  return `第 ${textChapters[0]}–${textChapters[textChapters.length - 1]} 章`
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
        <p>从左侧名册选择一位人物，这里会展开角色卡。</p>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="pc-loading">
        <Loader2 size={18} className="animate-spin" />
        正在整理角色卡…
      </div>
    )
  }

  const appearance = profile?.appearances.find((item) => item.chapters.some((chapter) => chapter > 0))
    ?? profile?.appearances[0]
  const description = appearance?.description || summary?.description || ""
  const fields = parseProfileFields(description)
  const coreFields = fieldsWithLabels(fields, CORE_LABELS)
  const voiceFields = fieldsWithLabels(fields, VOICE_LABELS)
  const roleFields = fields.filter((field) => ["身份", "作用"].includes(field.label))
  const sceneFields = fields.filter((field) => ["开篇处境", "当前处境", "处境", "位置"].includes(field.label))
  const behavior = fieldValue(fields, "行为驱动")
  const growth = fieldValue(fields, "成长弧线")
  const remainingFields = fields.filter((field) =>
    !CORE_LABELS.has(field.label)
    && !VOICE_LABELS.has(field.label)
    && !["身份", "作用", "开篇处境", "当前处境", "处境", "位置", "行为驱动", "成长弧线"].includes(field.label),
  )

  const relations = profile?.relations ?? []
  const experiences = profile?.experiences ?? []
  const plannedExperiences = experiences.filter((item) => item.chapter <= 0)
  const textExperiences = experiences.filter((item) => item.chapter > 0)
  const textChapterCount = summary?.chapter_count ?? 0
  const isPlanned = textChapterCount === 0
  const relationEvidenceCount = relations.reduce((count, relation) =>
    count + relation.stages.filter((stage) => stage.evidence?.trim()).length, 0)
  const textRelationEvidenceCount = relations.reduce((count, relation) =>
    count + relation.stages.filter((stage) =>
      stage.chapters.some((chapter) => chapter > 0) && stage.evidence?.trim()).length, 0)
  const textEvidenceCount = textExperiences.length + textRelationEvidenceCount
  const latestPlan = plannedExperiences[0]
  const storyFunction = fieldValue(fields, "作用")
    || growth
    || roleFields.find((field) => field.label === "身份")?.value
    || "这份档案还没有写明人物在故事里的功能。"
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

  return (
    <article className={`pc-card${compact ? " pc-card--compact" : ""}`} key={name}>
      <header className="pc-identity">
        <div className="pc-seal" aria-hidden="true">{name.slice(0, 1)}</div>
        <div className="pc-identity-copy">
          <div className="pc-name-row">
            <h2>{name}</h2>
            {summary && <span className="pc-badge core">{ROLE_LABELS[summary.role]}</span>}
            <span className="pc-badge">{isPlanned ? "正文未出场" : `${textChapterCount} 章 · 已登场`}</span>
            {!live && <span className="pc-badge preview">角色卡预览</span>}
          </div>
          <p className="pc-alias-line">
            {(profile?.aliases.length ?? 0) > 0
              ? profile!.aliases.map((alias) => alias.name).join("、")
              : "暂无别名"}
            {roleFields.length > 0 && (
              <>
                <span className="pc-dot" />
                {roleFields.map((field) => `${field.label}：${field.value}`).join(" · ")}
              </>
            )}
          </p>
          <div className="pc-meta-row">
            <span>{isPlanned ? "来自设定与规划档案" : `最近出场 第 ${summary?.last_chapter ?? 0} 章`}</span>
            <span>关系 {summary?.relation_count ?? relations.length} 人</span>
            <span>伏笔 {summary?.foreshadow_count ?? 0} 条</span>
          </div>
        </div>
        <div className="pc-identity-actions">
          {onEdit && (
            <button className="pc-timeline-button" type="button" onClick={onEdit}>
              <Pencil size={14} />
              修改
            </button>
          )}
          <button className="pc-timeline-button" type="button" onClick={onOpenTimeline}>
            <Clock3 size={14} />
            打开时间线
          </button>
        </div>
      </header>

      <div className="pc-source-strip">
        <span className="pc-source-item">
          <span className="pc-source-dot author" />
          设定字段 {fields.length} 项
        </span>
        <span className="pc-source-item">
          <span className="pc-source-dot text" />
          正文证据 {textEvidenceCount} 条
        </span>
        <span className="pc-source-item">
          <span className="pc-source-dot plan" />
          规划经历 {plannedExperiences.length} 条
        </span>
        <span className="pc-source-item">
          <span className="pc-source-dot author" />
          关系证据 {relationEvidenceCount} 条
        </span>
        <button className="pc-source-pull" type="button" onClick={openDrawer}>
          <FileText size={12} />
          来源抽屉
          <ChevronRight size={12} />
        </button>
      </div>
      <p className="pc-source-note">
        {isPlanned
          ? "正文还没有形成出场事实，先把规划档案拆成能用的角色卡。"
          : "设定、正文事实与关系证据分层显示。"}
      </p>

      <div className="pc-grid">
        <div className="pc-main-column">
          <section className="pc-section">
            <div className="pc-section-head">
              <h3><BookOpen size={16} />故事功能</h3>
              <span className="pc-source-tag author">作者设定</span>
            </div>
            <blockquote className="pc-thesis">
              <Quote size={18} />
              <p>{storyFunction}</p>
            </blockquote>
            {roleFields.length > 0 && (
              <div className="pc-role-facts">
                {roleFields.map((field) => (
                  <div key={field.label}>
                    <span>{field.label}</span>
                    <p>{field.value}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="pc-section">
            <div className="pc-section-head">
              <h3><UserRound size={16} />人物宪法</h3>
              <span className="pc-source-tag author">慢变量</span>
            </div>
            {coreFields.length > 0 ? (
              <div className="pc-core-grid">
                {coreFields.map((field) => (
                  <div className="pc-core-item" key={field.label}>
                    <span>{field.label}</span>
                    <p>{field.value}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="pc-section-empty">人物档案里还没有拆出性格、动机、恐惧或渴望。</p>
            )}
            {(behavior || growth) && (
              <div className="pc-growth-line">
                <span>{growth ? "成长弧线" : "行为驱动"}</span>
                <p>{growth || behavior}</p>
              </div>
            )}
          </section>

          <section className="pc-section">
            <div className="pc-section-head">
              <h3><Clock3 size={16} />当前状态</h3>
              <span className="pc-source-tag">{isPlanned ? "规划态" : "随正文更新"}</span>
            </div>
            <div className="pc-state-grid">
              <div className="pc-state-item">
                <span>出场状态</span>
                <strong>{isPlanned ? "正文未出场" : `已进入 ${textChapterCount} 章正文`}</strong>
                <small>{isPlanned ? "目前只有设定和规划，不冒充正文事实" : `最近更新到第 ${summary?.last_chapter ?? 0} 章`}</small>
              </div>
              <div className="pc-state-item">
                <span>最近节点</span>
                <strong>{latestPlan ? plannedPhase(latestPlan.summary) : "暂未记录"}</strong>
                <small>{latestPlan?.summary.replace(/【[^】]+】/, "") || "还没有可展示的规划经历"}</small>
              </div>
              <div className="pc-state-item">
                <span>开篇处境</span>
                <strong>{sceneFields[0]?.value || "档案未填写"}</strong>
                <small>{sceneFields[0] ? "来自人物档案" : "后续可从正文抽取"}</small>
              </div>
              <div className="pc-state-item">
                <span>知识边界</span>
                <strong>{textExperiences.length > 0 ? "已有正文事实" : "尚无正文事实"}</strong>
                <small>{textExperiences.length > 0 ? "可继续补“知道 / 不知道”字段" : "分析正文后再核对角色知道什么"}</small>
              </div>
            </div>

            {plannedExperiences.length > 0 && (
              <div className="pc-plan-track">
                <div className="pc-plan-head">
                  <strong>规划推进</strong>
                  <span>{plannedExperiences.length} 个节点</span>
                </div>
                {plannedExperiences.slice(0, 4).map((experience, index) => (
                  <div className="pc-plan-row" key={`${experience.summary}-${index}`}>
                    <span className="pc-plan-index">{index + 1}</span>
                    <div>
                      <strong>{plannedPhase(experience.summary)}</strong>
                      <p>{experience.summary.replace(/【[^】]+】/, "")}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        <aside className="pc-side-column">
          <section className="pc-section">
            <div className="pc-section-head">
              <h3><Network size={16} />关键关系</h3>
              <div className="pc-relation-actions">
                <span className="pc-source-tag">
                  {textRelationEvidenceCount > 0 ? "随正文更新" : "设定关系"}
                </span>
                {onOpenGraph && (
                  <button
                    className="pc-graph-trigger"
                    type="button"
                    onClick={onOpenGraph}
                    aria-label={`打开${name}的人物关系图谱`}
                  >
                    <Network size={13} />
                    关系图谱
                    <ChevronRight size={12} />
                  </button>
                )}
              </div>
            </div>
            {relations.length > 0 ? (
              <div className="pc-relations">
                {relations.map((relation) => {
                  const lastStage = relation.stages[relation.stages.length - 1]
                  const evidence = lastStage?.evidence || lastStage?.evidences?.[0] || ""
                  return (
                    <button
                      key={relation.other_person}
                      type="button"
                      className="pc-relation-row"
                      onClick={() => onSelectPerson(relation.other_person)}
                    >
                      <span className="pc-relation-main">
                        <strong>{relation.other_person}</strong>
                        <span className="pc-relation-state">{lastStage?.relation_type || "关联"}</span>
                        <span className="pc-relation-span">{chapterSpan(lastStage?.chapters ?? [])}</span>
                      </span>
                      {evidence && <span className="pc-relation-evidence">“{evidence}”</span>}
                    </button>
                  )
                })}
              </div>
            ) : (
              <p className="pc-section-empty">人物档案里还没有关系记录。</p>
            )}
          </section>

          <section className="pc-section">
            <div className="pc-section-head">
              <h3><MessageSquareText size={16} />说话与动作</h3>
              <span className="pc-source-tag author">可写进正文</span>
            </div>
            {voiceFields.length > 0 ? (
              <div className="pc-voice-list">
                {voiceFields.map((field) => (
                  <div key={field.label}>
                    <span>{field.label}</span>
                    <p>{field.value}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="pc-section-empty">尚无说话节奏、小动作或感知习惯。</p>
            )}
          </section>

          <section className="pc-section pc-drawer-section">
            <button
              className="pc-drawer-trigger"
              type="button"
              onClick={openDrawer}
              aria-haspopup="dialog"
            >
              <span className="pc-drawer-trigger-rail" aria-hidden="true" />
              <span className="pc-drawer-trigger-handle" aria-hidden="true" />
              <span className="pc-drawer-trigger-copy">
                <span className="pc-drawer-trigger-kicker">档案抽屉</span>
                <strong>设定、关系与原文来源</strong>
                <small>{fields.length} 项设定 · {relationEvidenceRows.length} 条关系原句 · {experiences.length} 段经历</small>
              </span>
              <span className="pc-drawer-trigger-arrow" aria-hidden="true">
                <ChevronRight size={16} />
              </span>
            </button>
          </section>

          <div className="pc-truth-note">
            <Link2 size={15} />
            <div>
              <strong>来源边界</strong>
              <p>
                {isPlanned
                  ? "这张卡只使用当前作品已有的人物档案与规划，不把“规划”冒充“正文已发生”。"
                  : "绿色事实来自正文抽取，棕色内容来自作者设定；出现问题时可回到原文定位。"}
              </p>
            </div>
          </div>
        </aside>
      </div>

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
                <span className="pc-drawer-kicker">档案抽屉</span>
                <DialogPrimitive.Title className="pc-drawer-title">
                  {name} · 来源与轨迹
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="pc-drawer-sub">
                  只展开已经存在的设定、关系原句和经历，不把规划冒充正文事实。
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
                    <p className="pc-drawer-empty">这份档案还没有可拆分的设定字段。</p>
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
                      {experiences.slice(0, 8).map((experience, index) => (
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
                      ? "这张卡目前只有作者设定与规划。正文证据保持为 0，等你真正写到正文后再更新。"
                      : "正文事实来自章节抽取，关系原句保留章节位置；作者设定与规划单独标记。"}
                  </p>
                  {remainingFields.length > 0 && (
                    <div className="pc-drawer-other">
                      <strong>其他档案</strong>
                      <p>{remainingFields.map((field) => `${field.label}：${field.value}`).join("；")}</p>
                    </div>
                  )}
                </section>
              </div>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </article>
  )
}
