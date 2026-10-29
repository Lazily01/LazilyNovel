/**
 * AnalysisLayout：世界观内所有 novel-scoped 页面的布局壳。
 *
 * 2026-09 UI 改版：顶部 9 个平级 tab → 左侧分组导航（按作者心智归组，
 * 见 AnalysisNav.tsx 顶部注释）。桌面端为「左导航栏 + 右内容列」；
 * 小屏（<md）降级为顶部身份条 + 横向滚动 chips。
 * 路由路径不变（/overview /persons /graph ...），仅布局与导航重排。
 */
import { useEffect, useState } from "react"
import { Outlet, useLocation, useNavigate } from "react-router-dom"
import { ArrowLeft, ScrollText } from "lucide-react"
import { fetchNovel } from "@/api/client"
import type { Novel } from "@/api/types"

import { NavBar, activeNavKey } from "./AnalysisNav"

export function AnalysisLayout() {
  const location = useLocation()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)

  // Extract novelId from the URL: /analysis/abc123 → abc123
  const segments = location.pathname.split("/").filter(Boolean)
  const novelId = segments.length >= 2 ? segments[1] : undefined
  const activeKey = novelId ? activeNavKey(location.pathname) : ""

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    fetchNovel(novelId)
      .then((data) => {
        if (!cancelled) setNovel(data)
      })
      .catch(() => {
        // 失败时不能原样保留：那会把上一个作品的书名留在顶栏（显示错作品）。
        // 置 null 会诚实地显示为未知。
        if (!cancelled) setNovel(null)
      })
    return () => {
      cancelled = true
    }
  }, [novelId])

  // Don't render the nav bar if novelId is missing (shouldn't happen in practice)
  if (!novelId) return <Outlet />

  const handleNavigate = (path: string) => navigate(`${path}/${novelId}`)

  /** 作品身份块：返回 + 书名 + 章数（导航栏顶部） */
  const identity = (
    <div className="flex min-w-0 items-center gap-2.5 px-3 py-3.5">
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
        <div className="truncate text-[11px] text-stone-400">
          {novel ? `${novel.total_chapters} 章 · 设定集` : ""}
        </div>
      </div>
    </div>
  )

  return (
    <div className="flex h-full flex-col bg-[var(--c-bg)]">
      {/* 顶部：作品身份 + 横向分组导航（桌面优先，无侧边栏） */}
      <div className="shrink-0 border-b border-stone-200/80 bg-[var(--c-surface)]">
        <div className="flex items-center justify-between gap-2">
          {identity}
        </div>
        <NavBar novelId={novelId} activeKey={activeKey} onNavigate={handleNavigate} />
      </div>

      {/* 内容区 */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <Outlet />
      </div>
    </div>
  )
}
