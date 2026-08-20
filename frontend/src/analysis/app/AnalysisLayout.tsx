import { useEffect, useState } from "react"
import { Outlet, useLocation, useNavigate } from "react-router-dom"
import { ArrowLeft, ScrollText } from "lucide-react"
import { fetchNovel } from "@/api/client"
import type { Novel } from "@/api/types"

import { cn } from "@/lib/utils"

// ── 顶部导航 ──
// 主应用已有左侧栏，设定模块用顶部 tab 导航（overflow-x-auto 支持横向滚动）。
// 页面：总概 / 人物 / 百科 / 伏笔 / 冲突 / 时间线 / 关系图 / 地图 / 势力 / 场景
// 「分析」页不再占 Tab：仅当作品未分析时作为引导页显示（见 AnalysisWorkspace）。
const NAV_TABS = [
  { key: "overview", label: "总概", path: "/overview" },
  { key: "outline", label: "大纲", path: "/outline" },
  { key: "persons", label: "人物", path: "/persons" },
  { key: "encyclopedia", label: "百科", path: "/encyclopedia" },
  { key: "foreshadowing", label: "伏笔", path: "/foreshadowing" },
  { key: "conflicts", label: "冲突", path: "/conflicts" },
  { key: "timeline", label: "时间线", path: "/timeline" },
  { key: "graph", label: "关系图", path: "/graph" },
  { key: "map", label: "地图", path: "/map" },
  { key: "factions", label: "势力", path: "/factions" },
  { key: "scenes", label: "场景", path: "/scenes" },
] as const

/**
 * Layout wrapper for all novel-scoped pages.
 * 顶部：作品身份条（返回 + 书名 + 同步状态）+ 一行 6 个 tab。
 *
 * 视觉采用主应用（懒人写作）风格：stone 边框 + emerald 高亮。
 */
export function AnalysisLayout() {
  const location = useLocation()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)

  // Extract novelId from the URL: /analysis/abc123 → abc123
  const segments = location.pathname.split("/").filter(Boolean)
  const novelId = segments.length >= 2 ? segments[1] : undefined

  // Detect active tab by exact first path segment. Prefix matching
  // (startsWith) falsely highlighted multiple tabs on nested paths like
  // /analysis/{id}/map — match "/analysis" vs "/map" exactly instead.
  const firstSegment = "/" + (segments[0] ?? "")
  const activeKey = NAV_TABS.find((t) => t.path === firstSegment)?.key ?? ""

  useEffect(() => {
    if (!novelId) return
    fetchNovel(novelId).then(setNovel).catch(() => {})
  }, [novelId])

  // Don't render the nav bar if novelId is missing (shouldn't happen in practice)
  if (!novelId) return <Outlet />

  return (
    <div className="flex h-full flex-col bg-[var(--c-bg)]">
      {/* 顶栏：作品身份条 + 6 tab 导航（同层） */}
      <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-stone-200/80 bg-[var(--c-surface)] px-4 py-2">
        <div className="flex min-w-0 max-w-[40%] items-center gap-2.5 shrink">
          <button
            onClick={() => navigate("/")}
            title="返回书架"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-stone-500 transition hover:bg-stone-100 hover:text-stone-900"
          >
            <ArrowLeft size={16} />
          </button>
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

        <nav className="flex min-w-0 flex-1 items-center justify-end gap-0.5 overflow-x-auto sm:justify-start sm:pl-4">
          {NAV_TABS.map((tab) => {
            const active = activeKey === tab.key
            return (
              <button
                key={tab.key}
                onClick={() => navigate(`${tab.path}/${novelId}`)}
                className={cn(
                  "relative shrink-0 rounded-lg px-3.5 py-1.5 text-[13px] transition whitespace-nowrap",
                  active
                    ? "bg-emerald-50 font-semibold text-emerald-800"
                    : "text-stone-600 hover:bg-stone-50 hover:text-stone-900",
                )}
              >
                {tab.label}
                {active && (
                  <span className="absolute inset-x-3 -bottom-[9px] h-[2.5px] rounded-full bg-[var(--c-brand)]" />
                )}
              </button>
            )
          })}
        </nav>

        <div className="hidden shrink-0 items-center gap-1.5 text-[10px] text-stone-400 lg:flex">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
          已同步
        </div>
      </header>

      {/* Page content */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <Outlet />
      </div>
    </div>
  )
}
