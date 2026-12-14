import { useEffect, useMemo, useState } from "react"
import { ExternalLink, MapPin, Shield, UserRound } from "lucide-react"
import type { PersonSummary } from "@/api/client"
import type { PersonProfile } from "@/api/types"
import { CATEGORY_LABELS, resolveCategoryColor, type GraphEdge, type GraphNode } from "@/lib/graphTypes"
import type { FactionGroup } from "@/lib/factionTopology"
import { formatChapterSpan, resolveRelationStage, summarizePersonItems } from "@/lib/personUtils"
import { EntityRelationGraph } from "@/components/visualization/EntityRelationGraph"
import { cn } from "@/lib/utils"

export type FolioTab = "rel" | "items" | "tl" | "ego"

const ROLE_LABELS: Record<PersonSummary["role"], string> = {
  main: "主角",
  major: "重要",
  minor: "配角",
}

interface Props {
  novelId?: string
  selectedNode: GraphNode
  selectedSummary: PersonSummary | null
  selectedProfile: PersonProfile | null
  profileLoading: boolean
  chapterCap?: number
  selectedNodeEdges: GraphEdge[]
  memberGroups: FactionGroup[]
  onSelectEdge: (source: string, target: string) => void
  onFocusPerson: (name: string) => void
  onOpenEntityDrawer: (name: string, type: "person" | "item" | "location", initialTab?: "bio" | "rel" | "tl" | "items") => void
  onNavigatePersonHub: (name: string) => void
}

function edgeEndpoints(edge: GraphEdge): { source: string; target: string } {
  return {
    source: typeof edge.source === "string" ? edge.source : edge.source.id,
    target: typeof edge.target === "string" ? edge.target : edge.target.id,
  }
}

export function PersonFolioInspector({
  selectedNode,
  selectedSummary,
  selectedProfile,
  profileLoading,
  chapterCap,
  selectedNodeEdges,
  memberGroups,
  onSelectEdge,
  onFocusPerson,
  onOpenEntityDrawer,
  onNavigatePersonHub,
}: Props) {
  const [tab, setTab] = useState<FolioTab>("rel")
  const [skinTick, setSkinTick] = useState(0)

  useEffect(() => {
    if (typeof MutationObserver === "undefined" || !document?.documentElement) return
    const obs = new MutationObserver(() => setSkinTick((n) => n + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-skin"] })
    return () => obs.disconnect()
  }, [])

  // 防止切人瞬间显示上一位缓存前的人物数据
  const activeProfile = selectedProfile?.name === selectedNode.id ? selectedProfile : null

  const scopedRawItems = useMemo(() => {
    const items = activeProfile?.items ?? []
    if (chapterCap == null) return items
    return items.filter((it) => it.chapter <= 0 || it.chapter <= chapterCap)
  }, [activeProfile?.items, chapterCap])

  const uniqueItems = useMemo(
    () => summarizePersonItems(scopedRawItems),
    [scopedRawItems],
  )

  const scopedExperiences = useMemo(() => {
    const list = activeProfile?.experiences ?? []
    if (chapterCap == null) return list
    return list.filter((ex) => ex.chapter <= 0 || ex.chapter <= chapterCap)
  }, [activeProfile?.experiences, chapterCap])

  const recentExperiences = useMemo(() => {
    return [...scopedExperiences].sort((a, b) => b.chapter - a.chapter).slice(0, 8)
  }, [scopedExperiences])

  // 当后端完整 profile 已到达时，优先取 stages 的演进标签对齐每条邻边
  const profileRelByOther = useMemo(() => {
    const m = new Map<string, PersonProfile["relations"][number]>()
    for (const r of activeProfile?.relations ?? []) {
      m.set(r.other_person, r)
    }
    return m
  }, [activeProfile?.relations])

  const egoNodes = useMemo(() => {
    void skinTick
    return selectedNodeEdges.map((edge) => {
      const { source, target } = edgeEndpoints(edge)
      const other = source === selectedNode.id ? target : source
      const rel = profileRelByOther.get(other)
      const resolved = rel ? resolveRelationStage(rel.stages) : null
      const fallbackType = edge.all_types?.length
        ? edge.all_types[edge.all_types.length - 1]
        : edge.relation_type || CATEGORY_LABELS[edge.category || "other"] || "关联"
      return {
        name: other,
        type: resolved?.currentType || fallbackType,
        color: resolveCategoryColor(edge.category || rel?.category || "other"),
      }
    })
  }, [selectedNodeEdges, selectedNode.id, profileRelByOther, skinTick])

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {/* 头部身份区 */}
      <div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-block rounded-full bg-[var(--c-brand-faint)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-brand-hover)]">
            {selectedSummary ? ROLE_LABELS[selectedSummary.role] : "人物"}
            {selectedNode.org ? ` · ${selectedNode.org}` : ""}
          </span>
          {memberGroups.slice(0, 2).map((g) => (
            <span
              key={g.id}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 py-0.5 text-[10.5px] text-[var(--c-text-soft)]"
            >
              <Shield size={9} style={{ color: g.color }} />
              {g.id}
            </span>
          ))}
        </div>
        <h2 className="font-display mt-2 text-2xl font-bold text-[var(--c-text)]">
          {selectedNode.id}
        </h2>
        <p className="mt-1 text-xs tabular-nums text-[var(--c-text-mute)]">
          {selectedNode.chapter_count > 0
            ? `已出场 ${selectedNode.chapter_count} 章 · ${selectedNodeEdges.length} 关系 · 点击画布原地切人`
            : "设定档案人物 · 待进入正文互动"}
        </p>
      </div>

      {selectedSummary?.description && (
        <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3 text-[12.5px] leading-relaxed text-[var(--c-text-soft)]">
          {selectedSummary.description}
        </div>
      )}

      {/* 案卷四签（单行紧凑防换行：关系 / 物品 / 轨迹 / 一跳图） */}
      <div
        role="tablist"
        aria-label="人物案卷分页"
        className="flex items-center justify-between gap-1 border-b border-[var(--c-border)] text-[12px]"
      >
        {[
          { id: "rel" as const, label: "关系", count: selectedNodeEdges.length },
          { id: "items" as const, label: "物品", count: uniqueItems.length },
          { id: "tl" as const, label: "经历", count: scopedExperiences.length },
          { id: "ego" as const, label: "一跳图", count: null },
        ].map((item) => {
          const active = tab === item.id
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setTab(item.id)}
              className={cn(
                "relative inline-flex shrink-0 items-center gap-1 whitespace-nowrap px-1.5 py-2 font-medium transition",
                active ? "font-semibold text-[var(--c-brand-hover)]" : "text-[var(--c-text-mute)] hover:text-[var(--c-text)]",
              )}
            >
              <span>{item.label}</span>
              {item.count !== null && item.count > 0 && (
                <span className="rounded-full bg-[var(--c-surface-soft)] px-1.5 text-[10px] tabular-nums text-[var(--c-text-soft)]">
                  {item.count}
                </span>
              )}
              {active && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-x-1 bottom-0 h-0.5 rounded-full bg-[var(--c-brand)]"
                />
              )}
            </button>
          )
        })}
      </div>

      {/* 案卷内容区 */}
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain pr-0.5">
        {tab === "rel" && (
          selectedNodeEdges.length > 0 ? (
            <div className="space-y-2">
              {selectedNodeEdges.map((edge) => {
                const { source, target } = edgeEndpoints(edge)
                const other = source === selectedNode.id ? target : source
                const rel = profileRelByOther.get(other)
                const resolved = rel ? resolveRelationStage(rel.stages) : null
                const typeLabel = resolved?.evolutionLabel || edge.relation_type
                const quote = resolved?.latestEvidence || edge.sample_evidence
                return (
                  <div
                    key={`${source}-${target}`}
                    className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-2.5 transition hover:border-[var(--c-border-strong)] hover:bg-[var(--c-surface)]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onFocusPerson(other)}
                        className="text-left text-[13px] font-semibold text-[var(--c-text)] hover:text-[var(--c-brand-hover)]"
                        title={`在图中切换到「${other}」`}
                      >
                        → {other}
                      </button>
                      <button
                        type="button"
                        onClick={() => onSelectEdge(source, target)}
                        className="rounded-md bg-[var(--c-brand-faint)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-brand-hover)] hover:bg-[var(--c-brand-soft)]"
                        title="查看双人演进详情"
                      >
                        {typeLabel}
                      </button>
                    </div>
                    {quote && (
                      <p className="mt-1 line-clamp-2 text-[11.5px] leading-relaxed text-[var(--c-text-mute)]">
                        “{quote}”
                      </p>
                    )}
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="py-2 text-xs leading-relaxed text-[var(--c-text-mute)]">
              当前章节范围内暂未抽出与其他人物的直接互动连线，已独立标于左下「待连线人物」列表。
            </p>
          )
        )}

        {tab === "items" && (
          profileLoading && !activeProfile ? (
            <p className="py-4 text-center text-xs text-[var(--c-text-mute)]">正在归并随身物品…</p>
          ) : uniqueItems.length === 0 ? (
            <p className="py-2 text-xs text-[var(--c-text-mute)]">当前范围暂无抽取到此人持有的物品记录。</p>
          ) : (
            <div className="space-y-2">
              <div className="text-[11px] text-[var(--c-text-mute)]">
                共 {uniqueItems.length} 件去重物品（源自 {scopedRawItems.length} 条出场记录）
              </div>
              <div className="grid grid-cols-1 gap-2">
                {uniqueItems.slice(0, 12).map((it) => {
                  const span = formatChapterSpan(it.firstChapter, it.lastChapter)
                  return (
                    <button
                      key={it.item_name}
                      type="button"
                      onClick={() => onOpenEntityDrawer(it.item_name, "item")}
                      className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-2.5 text-left transition hover:border-[var(--c-brand)] hover:bg-[var(--c-surface)]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <strong className="text-[12.5px] text-[var(--c-text)]">{it.item_name}</strong>
                        <span className="rounded bg-[var(--c-brand-faint)] px-1.5 py-0.5 text-[10.5px] font-semibold tabular-nums text-[var(--c-brand-hover)]">
                          {it.count > 1 ? `×${it.count}` : it.item_type}
                        </span>
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[10.5px] text-[var(--c-text-mute)]">
                        <span>{it.item_type}</span>
                        {span && <span className="tabular-nums">{span}</span>}
                      </div>
                      {(it.latestDescription || it.latestAction) && (
                        <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
                          {it.latestDescription || it.latestAction}
                        </p>
                      )}
                    </button>
                  )
                })}
              </div>
              {uniqueItems.length > 12 && (
                <button
                  type="button"
                  onClick={() => onOpenEntityDrawer(selectedNode.id, "person", "items")}
                  className="w-full rounded-lg border border-dashed border-[var(--c-border-strong)] py-1.5 text-[11.5px] text-[var(--c-text-soft)] hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                >
                  在案卷弹窗查看全部 {uniqueItems.length} 件物品 →
                </button>
              )}
            </div>
          )
        )}

        {tab === "tl" && (
          profileLoading && !activeProfile ? (
            <p className="py-4 text-center text-xs text-[var(--c-text-mute)]">正在读取章节行迹…</p>
          ) : recentExperiences.length === 0 ? (
            <p className="py-2 text-xs text-[var(--c-text-mute)]">当前范围暂无抽取到章节经历。</p>
          ) : (
            <div className="space-y-2">
              {recentExperiences.map((ex, idx) => (
                <div
                  key={`${ex.chapter}-${idx}`}
                  className="rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-2.5"
                >
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="font-semibold tabular-nums text-[var(--c-brand-brown)]">第 {ex.chapter} 章</span>
                    {ex.location && (
                      <button
                        type="button"
                        onClick={() => onOpenEntityDrawer(ex.location!, "location")}
                        className="inline-flex items-center gap-0.5 rounded bg-[var(--c-surface)] px-1.5 py-0.5 text-[10.5px] text-[var(--c-text-soft)] hover:text-[var(--c-brand-hover)]"
                      >
                        <MapPin size={9} />
                        {ex.location}
                      </button>
                    )}
                  </div>
                  <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--c-text-soft)]">{ex.summary}</p>
                </div>
              ))}
              {scopedExperiences.length > recentExperiences.length && (
                <button
                  type="button"
                  onClick={() => onOpenEntityDrawer(selectedNode.id, "person", "tl")}
                  className="w-full rounded-lg border border-dashed border-[var(--c-border-strong)] py-1.5 text-[11.5px] text-[var(--c-text-soft)] hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                >
                  查看全部 {scopedExperiences.length} 条时间线 →
                </button>
              )}
            </div>
          )
        )}

        {tab === "ego" && (
          <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-bg)] p-2">
            <EntityRelationGraph
              center={selectedNode.id}
              nodes={egoNodes}
              height={236}
              onOpen={(name) => onFocusPerson(name)}
            />
            <p className="mt-1.5 text-center text-[10.5px] text-[var(--c-text-mute)]">
              点击图中邻居节点可直接切入聚焦
            </p>
          </div>
        )}
      </div>

      {/* 底部动作条：原地打开侧滑案卷抽屉 / 跳转整页工作台 */}
      <div className="grid grid-cols-2 gap-2 pt-1">
        <button
          type="button"
          onClick={() => onOpenEntityDrawer(selectedNode.id, "person", tab === "ego" ? "rel" : tab)}
          className="inline-flex h-9 items-center justify-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-brand-faint)] px-2 text-xs font-semibold text-[var(--c-brand-hover)] transition hover:border-[var(--c-brand)] active:scale-[0.98]"
        >
          <ExternalLink size={12} />
          完整案卷抽屉
        </button>
        <button
          type="button"
          onClick={() => onNavigatePersonHub(selectedNode.id)}
          className="inline-flex h-9 items-center justify-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 text-xs font-medium text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)] active:scale-[0.98]"
        >
          <UserRound size={12} />
          人物工作台
        </button>
      </div>
    </div>
  )
}
