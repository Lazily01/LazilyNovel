import { useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import {
  ArrowRight,
  BookMarked,
  CircleAlert,
  Flag,
  GitBranch,
  Map,
  Network,
  ShieldAlert,
  Users,
  type ComponentType,
} from "lucide-react"
import { fetchNovel, fetchNovelStats, fetchPersons } from "../../api/client"
import { listChapters } from "../../../lib/api/chapters"

/**
 * 总概右侧栏：档案目录（跳页导航）+ 现在要处理。
 *
 * 2026-09-13 改版：原 WorldDesk 桌面卡拆散——
 * - 分析进度 → WorldStatusStrip（主栏顶部细状态条）
 * - 档案目录 → 本组件侧栏紧凑列表，点击直接跳页（不再弹窗）
 * - 目录项不再显示数量（用户确认）
 * - 现在要处理 → 侧栏底部待办卡
 */

type DeskData = {
  novel: { analysis_progress?: number; total_chapters?: number } | null
  stats: { chapters: { analyzed: number; total: number } } | null
  persons: { first_chapter: number }[]
  actualTotal: number
}

const EMPTY: DeskData = { novel: null, stats: null, persons: [], actualTotal: 0 }

/** 总概页共享的进度/待办数据（状态条与侧栏共用一次取数） */
export function useWorldDeskData(novelId: string) {
  const [data, setData] = useState<DeskData>(EMPTY)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    void Promise.allSettled([fetchNovel(novelId), fetchNovelStats(novelId), fetchPersons(novelId)]).then(
      ([novel, stats, persons]) => {
        if (cancelled) return
        setData((prev) => ({
          ...prev,
          novel: novel.status === "fulfilled" ? novel.value : null,
          stats: stats.status === "fulfilled" ? stats.value : null,
          persons: persons.status === "fulfilled" ? persons.value.persons : [],
        }))
        setLoading(false)
      },
    )
    // 实际章节数：主应用章节数据（删章后 total_chapters 会陈旧，不直接用）
    import("../../../lib/api/chapters")
      .then(({ listChapters }) => listChapters(Number(novelId)))
      .then((chs) => { if (!cancelled) setData((prev) => ({ ...prev, actualTotal: chs.length })) })
      .catch(() => {})
    return () => { cancelled = true }
  }, [novelId])

  const analyzed = data.stats?.chapters.analyzed ?? Math.round((data.novel?.analysis_progress ?? 0) * (data.novel?.total_chapters ?? 0))
  const total = data.actualTotal || data.stats?.chapters.total || data.novel?.total_chapters || 0
  const progress = total > 0 ? Math.min(100, Math.round((analyzed / total) * 100)) : 0
  const plannedPersons = data.persons.filter((p) => p.first_chapter === 0).length

  return { data, loading, analyzed, total, progress, plannedPersons }
}

/** 主栏顶部：章节分析进度细状态条 */
export function WorldStatusStrip({ loading, analyzed, total, progress }: {
  loading: boolean; analyzed: number; total: number; progress: number
}) {
  if (total === 0) return null
  return (
    <div className="mb-4 flex items-center gap-3.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5 shadow-sm">
      <span className="whitespace-nowrap text-xs text-stone-500">
        {loading ? "正在核对档案" : `已分析 ${Math.min(analyzed, total)} / ${total} 章`}
      </span>
      <div
        className="h-1 flex-1 overflow-hidden rounded-full bg-[var(--c-border)]"
        role="progressbar"
        aria-valuenow={progress}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="章节分析进度"
      >
        <div className="h-full rounded-full bg-[var(--c-brand)] transition-[width]" style={{ width: `${progress}%` }} />
      </div>
      <span className="text-xs tabular-nums text-stone-500">{progress}%</span>
    </div>
  )
}

// ─── 侧栏档案目录 ───────────────────────────────────────────────────────────
interface SideLinkProps {
  icon: ComponentType<{ size?: number; className?: string }>
  title: string
  detail: string
  onClick: () => void
}

function SideLink({ icon: Icon, title, detail, onClick }: SideLinkProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
    >
      <span className="grid size-[30px] shrink-0 place-items-center rounded-[8px] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)] transition group-hover:bg-[var(--c-brand-faint)] group-hover:text-[var(--c-brand-hover)]">
        <Icon size={15} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-semibold leading-snug text-stone-800">{title}</span>
        <span className="block truncate text-[11px] leading-snug text-stone-400">{detail}</span>
      </span>
      <ArrowRight size={13} className="shrink-0 text-stone-300 transition group-hover:translate-x-0.5 group-hover:text-emerald-600" />
    </button>
  )
}

function SideGroupLabel({ children }: { children: string }) {
  return (
    <div className="mb-1 mt-2 flex items-center gap-1.5 px-2 text-[11px] font-semibold text-emerald-700">
      <span className="size-1 rounded-full bg-[var(--c-brand)]" />
      {children}
    </div>
  )
}

export function WorldDirectory({ novelId, plannedPersons, analyzed, total }: {
  novelId: string; plannedPersons: number; analyzed: number; total: number
}) {
  const navigate = useNavigate()
  const go = (path: string) => navigate(`${path}/${novelId}`)

  return (
    <div className="wb-card mb-4 px-2.5 py-3">
      <p className="wb-flabel px-2 pb-1">档案目录</p>

      <SideGroupLabel>人物与世界</SideGroupLabel>
      <SideLink icon={Users} title="人物档案" detail="画像、经历与状态" onClick={() => go("/persons")} />
      <SideLink icon={Network} title="人物关系图" detail="关系与路径查找" onClick={() => go("/graph")} />
      <SideLink icon={BookMarked} title="世界百科" detail="地点、物品、组织与概念" onClick={() => go("/encyclopedia")} />
      <SideLink icon={Map} title="地点地图" detail="空间层级与路径" onClick={() => go("/map")} />

      <SideGroupLabel>剧情结构</SideGroupLabel>
      <SideLink icon={Flag} title="伏笔记录" detail="待回收与计划中的线索" onClick={() => go("/foreshadowing")} />
      <SideLink icon={GitBranch} title="全书时间线" detail="按章节追溯事件" onClick={() => go("/timeline")} />
      <SideLink icon={ShieldAlert} title="一致性检查" detail="人物、时间与设定冲突" onClick={() => go("/conflicts")} />
    </div>
  )
}

/** 侧栏底部：现在要处理 */
export function WorldTodos({ novelId, plannedPersons, analyzed, total }: {
  novelId: string; plannedPersons: number; analyzed: number; total: number
}) {
  const navigate = useNavigate()
  const go = (path: string) => navigate(`${path}/${novelId}`)
  const openPersons = () => go("/persons")

  return (
    <div className="wb-card px-3.5 py-3">
      <h2 className="font-display text-[14px] font-bold" style={{ color: "var(--c-text)" }}>现在要处理</h2>
      <button
        type="button"
        onClick={() => go("/conflicts")}
        className="mt-2.5 flex w-full items-start gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
      >
        <CircleAlert size={15} className="mt-0.5 shrink-0 text-amber-700" />
        <span className="flex-1">
          <b className="block text-[12.5px] text-stone-800">运行一致性检查</b>
          <span className="mt-0.5 block text-[11px] leading-relaxed text-stone-500">核对人物状态、地点和时间是否与前文冲突。</span>
        </span>
        <ArrowRight size={13} className="mt-1 shrink-0 text-stone-300" />
      </button>
      {plannedPersons > 0 && (
        <button
          type="button"
          onClick={openPersons}
          className="mt-2 flex w-full items-start gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
        >
          <Network size={15} className="mt-0.5 shrink-0 text-emerald-700" />
          <span className="flex-1">
            <b className="block text-[12.5px] text-stone-800">核对 {plannedPersons} 位规划人物</b>
            <span className="mt-0.5 block text-[11px] leading-relaxed text-stone-500">已进入设定集，尚未在正文形成出场证据。</span>
          </span>
          <ArrowRight size={13} className="mt-1 shrink-0 text-stone-300" />
        </button>
      )}
      {total > analyzed && (
        <button
          type="button"
          onClick={() => go("/analysis")}
          className="mt-2 flex w-full items-start gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-2.5 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30"
        >
          <BookMarked size={15} className="mt-0.5 shrink-0 text-stone-500" />
          <span className="flex-1">
            <b className="block text-[12.5px] text-stone-800">还有 {total - analyzed} 章未进入档案</b>
            <span className="mt-0.5 block text-[11px] leading-relaxed text-stone-500">同步后人物、关系、伏笔和时间线会一起更新。</span>
          </span>
          <ArrowRight size={13} className="mt-1 shrink-0 text-stone-300" />
        </button>
      )}
    </div>
  )
}
