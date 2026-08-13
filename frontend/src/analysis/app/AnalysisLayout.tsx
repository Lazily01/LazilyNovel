import { useEffect, useState } from "react"
import { Outlet, useLocation, useNavigate } from "react-router-dom"
import { ArrowLeft } from "lucide-react"
import { fetchNovel } from "@/api/client"
import type { Novel } from "@/api/types"

import { GuidedTourBubble } from "@/components/shared/GuidedTourBubble"
import { useTourStore, TOUR_STEPS, TOTAL_TOUR_STEPS } from "@/stores/tourStore"
import { cn } from "@/lib/utils"

const NAV_TABS = [
  { key: "read", label: "原文", path: "/read" },
  { key: "analysis", label: "分析", path: "/analysis" },
  { key: "timeline", label: "时间线", path: "/timeline" },
  { key: "graph", label: "关系图", path: "/graph" },
  { key: "map", label: "地图", path: "/map" },
  { key: "encyclopedia", label: "百科", path: "/encyclopedia" },
  { key: "foreshadowing", label: "伏笔", path: "/foreshadowing" },
  { key: "chat", label: "问答", path: "/chat" },
  { key: "conflicts", label: "冲突", path: "/conflicts" },
  { key: "export", label: "导出", path: "/export" },
] as const

// Map tour steps 1-3 to nav tab keys
const TOUR_TAB_MAP: Record<number, string> = {
  1: "graph",
  2: "map",
  3: "chat",
}

/**
 * Layout wrapper for all novel-scoped pages.
 * Provides a unified top navigation bar.
 *
 * 视觉采用主应用（LazilyNovel）风格：stone 边框 + emerald 高亮，
 * 而非上游项目的 shadcn 默认样式。
 */
export function AnalysisLayout() {
  const location = useLocation()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)
  const { currentStep, dismissed, nextStep, dismiss } = useTourStore()

  // Extract novelId from the URL: /read/abc123 → abc123
  const segments = location.pathname.split("/").filter(Boolean)
  const novelId = segments.length >= 2 ? segments[1] : undefined

  // Detect active tab from path prefix
  const activeKey = NAV_TABS.find((t) => location.pathname.startsWith(t.path))?.key ?? ""

  useEffect(() => {
    if (!novelId) return
    fetchNovel(novelId).then(setNovel).catch(() => {})
  }, [novelId])

  // Show tour bubble on a specific tab?
  const tourTabKey = novel?.is_sample && !dismissed && currentStep >= 1 && currentStep <= 3
    ? TOUR_TAB_MAP[currentStep]
    : null

  // Don't render the nav bar if novelId is missing (shouldn't happen in practice)
  if (!novelId) return <Outlet />

  return (
    <div className="flex h-screen flex-col bg-background">
      {/* 顶部导航 — 主应用风格 */}
      <header className="flex shrink-0 items-center gap-3 border-b border-stone-200/80 bg-white px-4">
        <button
          className="flex items-center gap-1.5 py-2.5 text-sm text-stone-600 hover:text-stone-900 transition whitespace-nowrap"
          onClick={() => navigate("/")}
          title="返回书架"
        >
          <ArrowLeft size={16} className="shrink-0" />
          <span className="max-w-40 truncate">{novel?.title ?? "..."}</span>
        </button>

        <div className="h-4 w-px bg-stone-200" />

        <nav className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto">
          {NAV_TABS.map((tab) => {
            const active = activeKey === tab.key
            return (
              <div key={tab.key} className="relative shrink-0">
                <button
                  onClick={() => navigate(`${tab.path}/${novelId}`)}
                  className={cn(
                    "rounded-lg px-3 py-1.5 text-sm transition whitespace-nowrap",
                    active
                      ? "bg-emerald-50 font-semibold text-emerald-700"
                      : "text-stone-600 hover:bg-stone-50 hover:text-stone-900",
                  )}
                >
                  {tab.label}
                </button>
                {tourTabKey === tab.key && (
                  <GuidedTourBubble
                    step={currentStep}
                    totalSteps={TOTAL_TOUR_STEPS}
                    message={TOUR_STEPS[currentStep].message}
                    onNext={nextStep}
                    onDismiss={dismiss}
                    position="bottom"
                  />
                )}
              </div>
            )
          })}
        </nav>
      </header>

      {/* Page content */}
      <div className="flex-1 overflow-hidden">
        <Outlet />
      </div>
    </div>
  )
}
