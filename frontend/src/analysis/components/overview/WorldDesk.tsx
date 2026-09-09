/**
 * 世界观入口页（WorldDesk）· 圣经卡同款皮 · 桌面优先
 * 2026-09-07（PM取舍）：
 * - 目录点击不再跳页：人物档案/关系图/百科/伏笔 → 居中弹窗（EntityModal）
 * - 砍掉「场景库/分析控制台/文风指纹」等入口（已有专页，不在目录重复堆砌；
 *   目录只留"档案查阅类"高频入口，创作工具从侧边导航走）
 * - CTA 全部数字/「›」统一
 */
import { useEffect, useMemo, useState, type ComponentType } from "react"
import { useNavigate } from "react-router-dom"
import {
  ArrowRight,
  BookMarked,
  CircleAlert,
  Crown,
  Flag,
  GitBranch,
  Map,
  Network,
  ShieldAlert,
  Users,
} from "lucide-react"
import {
  fetchEncyclopediaEntries,
  fetchForeshadowing,
  fetchGraphData,
  fetchNovel,
  fetchNovelStats,
  fetchPersons,
  type NovelStats,
  type PersonSummary,
} from "../../api/client"
import type { Novel } from "../../api/types"
import EntityModal from "@/components/person/EntityModal"
import { PersonPickerModal } from "@/components/person/PersonPickerModal"

type DeskData = {
  novel: Novel | null
  stats: NovelStats | null
  persons: PersonSummary[]
  graphNodes: number
  graphEdges: number
  encyclopedia: number
  pendingForeshadowing: number
}

const EMPTY: DeskData = {
  novel: null,
  stats: null,
  persons: [],
  graphNodes: 0,
  graphEdges: 0,
  encyclopedia: 0,
  pendingForeshadowing: 0,
}

interface Props {
  novelId: string
}

interface DeskLinkProps {
  icon: ComponentType<{ size?: number; className?: string }>
  title: string
  detail: string
  value: number | string
  onClick: () => void
}

function DeskLink({ icon: Icon, title, detail, value, onClick }: DeskLinkProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex w-full items-center gap-3 border-b border-dashed border-[rgb(230_223_207_/_0.7)] px-1 py-2.5 text-left last:border-b-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
    >
      <span className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-[var(--c-brand-brown-soft)] text-[var(--c-brand-brown)] transition group-hover:bg-[var(--c-brand-faint)] group-hover:text-[var(--c-brand-hover)]">
        <Icon size={15} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-semibold text-stone-800">{title}</span>
        <span className="mt-0.5 block truncate text-[11px] text-stone-400">{detail}</span>
      </span>
      <span className="font-display text-lg font-bold tabular-nums text-stone-800">{value}</span>
      <ArrowRight size={14} className="text-stone-300 transition group-hover:translate-x-0.5 group-hover:text-emerald-600" />
    </button>
  )
}

export default function WorldDesk({ novelId }: Props) {
  const navigate = useNavigate()
  const [data, setData] = useState<DeskData>(EMPTY)
  const [loading, setLoading] = useState(true)
  const [actualTotal, setActualTotal] = useState(0)
  /** 档案弹窗：{type, name} | null */
  const [modal, setModal] = useState<{ type: "person" | "location" | "item" | "org"; name: string } | null>(null)
  /** 人物列表弹窗 */
  const [pickerOpen, setPickerOpen] = useState(false)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    void Promise.allSettled([
      fetchNovel(novelId),
      fetchNovelStats(novelId),
      fetchPersons(novelId),
      fetchGraphData(novelId),
      fetchEncyclopediaEntries(novelId),
      fetchForeshadowing(novelId),
    ]).then(([novel, stats, persons, graph, encyclopedia, foreshadowing]) => {
      if (cancelled) return
      const graphValue = graph.status === "fulfilled" ? graph.value : {}
      const foreshadowingRows = foreshadowing.status === "fulfilled" ? foreshadowing.value.foreshadowing : []
      setData({
        novel: novel.status === "fulfilled" ? novel.value : null,
        stats: stats.status === "fulfilled" ? stats.value : null,
        persons: persons.status === "fulfilled" ? persons.value.persons : [],
        graphNodes: Array.isArray(graphValue.nodes) ? graphValue.nodes.length : 0,
        graphEdges: Array.isArray(graphValue.edges) ? graphValue.edges.length : 0,
        encyclopedia: encyclopedia.status === "fulfilled" ? encyclopedia.value.entries.length : 0,
        pendingForeshadowing: foreshadowingRows.filter((item) => item.status === "pending").length,
      })
      setLoading(false)
    })
    return () => { cancelled = true }
  }, [novelId])

  // 实际章节数：主应用章节数据（删章后 total_chapters 会陈旧，不直接用）
  useEffect(() => {
    let cancelled = false
    import("../../../lib/api/chapters")
      .then(({ listChapters }) => listChapters(Number(novelId)))
      .then((chs) => { if (!cancelled) setActualTotal(chs.length) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [novelId])

  const analyzed = data.stats?.chapters.analyzed ?? Math.round((data.novel?.analysis_progress ?? 0) * (data.novel?.total_chapters ?? 0))
  const total = actualTotal || data.stats?.chapters.total || data.novel?.total_chapters || 0
  const progress = total > 0 ? Math.min(100, Math.round((analyzed / total) * 100)) : 0
  const plannedPersons = useMemo(() => data.persons.filter((person) => person.first_chapter === 0).length, [data.persons])
  const go = (path: string) => navigate(`${path}/${novelId}`)

  /** 目录项：点击优先开弹窗（人物先弹列表，选人进档案） */
  const openPersons = () => setPickerOpen(true)

  return (
    <section className="wb-card mb-5">
      <header className="wb-head">
        <span className="wb-pill">作品档案</span>
        <h1 className="wb-title">世界观总览</h1>
        <span className="wb-source">规划设定与正文事实分层呈现 · 点击条目查看档案</span>
      </header>

      {/* 进度行 */}
      <div className="border-b border-dashed border-[rgb(213_204_182_/_0.7)] px-6 py-3">
        <div className="flex items-center justify-between text-[11px] text-stone-500">
          <span>{loading ? "正在核对档案" : `已分析 ${Math.min(analyzed, total)} / ${total} 章`}</span>
          <b className="text-stone-800">{progress}%</b>
        </div>
        <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[var(--c-border)]">
          <div className="h-full rounded-full bg-gradient-to-r from-[var(--c-brand)] to-[var(--c-brand-hover)] transition-[width]" style={{ width: `${progress}%` }} />
        </div>
      </div>

      <div className="grid 2xl:grid-cols-[1.35fr_.9fr]">
        <div className="border-b border-dashed border-[rgb(213_204_182_/_0.7)] px-5 py-4 sm:px-6 2xl:border-b-0 2xl:border-r">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="font-display text-[15px] font-bold" style={{ color: "var(--c-text)" }}>档案目录</h2>
            <span className="text-[10px]" style={{ color: "var(--c-text-mute)" }}>点击查看档案 · 浏览全部走左侧导航</span>
          </div>
          <div className="wb-flabel">人物与世界</div>
          <div className="grid xl:grid-cols-2 xl:gap-x-5">
            <DeskLink icon={Users} title="人物档案" detail={plannedPersons ? `${plannedPersons} 位规划人物尚未在正文出场` : "人物画像、经历与当前状态"} value={data.persons.length} onClick={openPersons} />
            <DeskLink icon={Network} title="人物关系图" detail={plannedPersons ? "空心节点代表规划设定" : "全书关系与路径查找"} value={data.graphEdges} onClick={() => go("/graph")} />
            <DeskLink icon={Crown} title="势力网络" detail="组织成员、阵营与从属关系" value="›" onClick={() => go("/factions")} />
            <DeskLink icon={BookMarked} title="世界百科" detail="地点、物品、组织与概念" value={data.encyclopedia} onClick={() => go("/encyclopedia")} />
            <DeskLink icon={Map} title="地点地图" detail="空间层级、路径与地理关系" value="›" onClick={() => go("/map")} />
          </div>
          <div className="wb-flabel mt-3">剧情结构</div>
          <div className="grid xl:grid-cols-2 xl:gap-x-5">
            <DeskLink icon={Flag} title="伏笔记录" detail="待回收与计划中的线索" value={data.pendingForeshadowing} onClick={() => go("/foreshadowing")} />
            <DeskLink icon={ShieldAlert} title="一致性检查" detail="定位人物、时间与设定冲突" value="›" onClick={() => go("/conflicts")} />
            <DeskLink icon={GitBranch} title="全书时间线" detail="按章节追溯事件变化" value="›" onClick={() => go("/timeline")} />
            <DeskLink icon={BookMarked} title="大纲规划" detail="卷目标、章节节拍与写作进度" value="›" onClick={() => go("/chapmap")} />
          </div>
        </div>

        <aside className="px-5 py-4 sm:px-6">
          <div className="flex items-center justify-between">
            <h2 className="font-display text-[15px] font-bold" style={{ color: "var(--c-text)" }}>现在要处理</h2>
          </div>
          <button type="button" onClick={() => go("/conflicts")} className="mt-3 flex w-full items-start gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)]">
            <CircleAlert size={17} className="mt-0.5 shrink-0 text-amber-700" />
            <span className="flex-1">
              <b className="block text-[13px] text-stone-800">运行一致性检查</b>
              <span className="mt-1 block text-[11px] leading-relaxed text-stone-500">核对人物状态、地点和时间是否与前文冲突。</span>
            </span>
            <ArrowRight size={14} className="mt-1 text-stone-300" />
          </button>
          {plannedPersons > 0 && (
            <button type="button" onClick={openPersons} className="mt-2.5 flex w-full items-start gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)]">
              <Network size={17} className="mt-0.5 shrink-0 text-emerald-700" />
              <span className="flex-1">
                <b className="block text-[13px] text-stone-800">核对 {plannedPersons} 位规划人物</b>
                <span className="mt-1 block text-[11px] leading-relaxed text-stone-500">他们已进入设定集，但尚未在正文形成出场证据。</span>
              </span>
              <ArrowRight size={14} className="mt-1 text-stone-300" />
            </button>
          )}
          {total > analyzed && (
            <button type="button" onClick={() => go("/analysis")} className="mt-2.5 flex w-full items-start gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)]">
              <BookMarked size={17} className="mt-0.5 shrink-0 text-stone-500" />
              <span className="flex-1">
                <b className="block text-[13px] text-stone-800">还有 {total - analyzed} 章未进入档案</b>
                <span className="mt-1 block text-[11px] leading-relaxed text-stone-500">同步后人物、关系、伏笔和时间线会一起更新。</span>
              </span>
              <ArrowRight size={14} className="mt-1 text-stone-300" />
            </button>
          )}
        </aside>
      </div>

      {/* 档案弹窗：目录直开，不跳页 */}
      {pickerOpen && (
        <PersonPickerModal
          novelId={novelId}
          persons={data.persons}
          onPick={(n) => { setPickerOpen(false); setModal({ type: "person", name: n }) }}
          onOpenPage={() => go("/persons")}
          onClose={() => setPickerOpen(false)}
        />
      )}
      {modal && (
        <EntityModal
          novelId={novelId}
          type={modal.type}
          name={modal.name}
          onClose={() => setModal(null)}
        />
      )}
    </section>
  )
}
