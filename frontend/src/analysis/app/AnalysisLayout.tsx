import { useEffect, useState } from "react"
import { Outlet, useLocation, useNavigate } from "react-router-dom"
import {
  ArrowLeft,
  BookOpen,
  Clapperboard,
  Clock,
  Flag,
  Map,
  MessageCircle,
  Network,
  ScrollText,
  TriangleAlert,
  Users,
  Workflow,
  type LucideIcon,
} from "lucide-react"
import { fetchNovel } from "@/api/client"
import type { Novel } from "@/api/types"

import { cn } from "@/lib/utils"

// ── 设定集目录（左侧导航） ──
// 设计语言：warm-editorial（暖纸 + 衬线 + 克制）。目录感导航取代顶部 tab，
// 让「设定」更像一本作品设定集：章节目录在左，内容在右。
interface NavItem {
  key: string
  label: string
  path: string
  icon: LucideIcon
}

interface NavGroup {
  label: string
  items: NavItem[]
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: "创作",
    items: [
      { key: "analysis", label: "分析", path: "/analysis", icon: Workflow },
    ],
  },
  {
    label: "可视化",
    items: [
      { key: "graph", label: "关系图", path: "/graph", icon: Network },
      { key: "map", label: "地图", path: "/map", icon: Map },
      { key: "timeline", label: "时间线", path: "/timeline", icon: Clock },
    ],
  },
  {
    label: "设定集",
    items: [
      { key: "encyclopedia", label: "百科", path: "/encyclopedia", icon: BookOpen },
      { key: "foreshadowing", label: "伏笔", path: "/foreshadowing", icon: Flag },
      { key: "factions", label: "势力", path: "/factions", icon: Users },
    ],
  },
  {
    label: "工具",
    items: [
      { key: "chat", label: "问答", path: "/chat", icon: MessageCircle },
      { key: "conflicts", label: "冲突", path: "/conflicts", icon: TriangleAlert },
      { key: "scenes", label: "场景", path: "/scenes", icon: Clapperboard },
    ],
  },
]

const ALL_ITEMS = NAV_GROUPS.flatMap((g) => g.items)

/**
 * 作品分析布局：左侧目录导航 + 顶部作品身份条 + 内容区。
 *
 * 设计语言：warm-editorial——暖纸背景、衬线标题、克制描边、无重阴影。
 * 目录导航让 10 个视图从"挤一行的 tab"变成"设定集的章节"。
 */
export function AnalysisLayout() {
  const location = useLocation()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)

  // Extract novelId from the URL: /analysis/abc123 → abc123
  const segments = location.pathname.split("/").filter(Boolean)
  const novelId = segments.length >= 2 ? segments[1] : undefined

  // Detect active item from path prefix
  const activeKey = ALL_ITEMS.find((t) => location.pathname.startsWith(t.path))?.key ?? ""

  useEffect(() => {
    if (!novelId) return
    fetchNovel(novelId).then(setNovel).catch(() => {})
  }, [novelId])

  // Don't render the nav bar if novelId is missing (shouldn't happen in practice)
  if (!novelId) return <Outlet />

  return (
    <div className="flex h-full flex-col bg-[var(--c-bg)]">
      {/* 顶部身份条：作品名 + 返回 */}
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-4">
        <button
          onClick={() => navigate("/")}
          title="返回书架"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-stone-500 transition hover:bg-[var(--c-surface-soft)] hover:text-stone-900"
        >
          <ArrowLeft size={16} />
        </button>
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[var(--c-brand)] text-white">
            <ScrollText size={14} />
          </div>
          <div className="min-w-0">
            <div className="font-display truncate text-sm font-bold text-stone-900">
              {novel?.title ?? "..."}
            </div>
            <div className="truncate text-[10px] text-stone-400">
              {novel ? `${novel.total_chapters} 章 · 设定集` : ""}
            </div>
          </div>
        </div>
        <div className="ml-auto flex items-center gap-1.5 text-[10px] text-stone-400">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
          已同步
        </div>
      </header>

      {/* 主体：左侧目录 + 内容 */}
      <div className="flex min-h-0 flex-1">
        {/* 左侧目录导航 */}
        <aside className="flex w-52 shrink-0 flex-col overflow-y-auto border-r border-[var(--c-border)] bg-[var(--c-surface)]/60 py-3">
          {NAV_GROUPS.map((group) => (
            <div key={group.label} className="mb-1.5">
              <div className="px-4 py-1.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-stone-400">
                {group.label}
              </div>
              {group.items.map((item) => {
                const active = activeKey === item.key
                const Icon = item.icon
                return (
                  <button
                    key={item.key}
                    onClick={() => navigate(`${item.path}/${novelId}`)}
                    className={cn(
                      "relative flex w-full items-center gap-2.5 px-4 py-[7px] text-[13px] transition-colors",
                      active
                        ? "bg-[var(--c-brand-soft)]/50 font-medium text-emerald-800"
                        : "text-stone-600 hover:bg-[var(--c-surface-soft)] hover:text-stone-900",
                    )}
                  >
                    {active && (
                      <span className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-[var(--c-brand)]" />
                    )}
                    <Icon size={15} className={cn("shrink-0", active ? "text-emerald-600" : "text-stone-400")} />
                    {item.label}
                  </button>
                )
              })}
            </div>
          ))}
        </aside>

        {/* 内容区 */}
        <div className="min-w-0 flex-1 overflow-hidden bg-[var(--c-surface)]">
          <Outlet />
        </div>
      </div>
    </div>
  )
}
