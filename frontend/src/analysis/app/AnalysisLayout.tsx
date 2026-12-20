/**
 * AnalysisLayout：世界观单书沉浸式顶栏布局壳（2026-12 改版）。
 *
 * 去掉旧版 212px 二级左轨与外层 Sidebar 的嵌套挤压，顶部改为 50px 单行工作台顶栏：
 *   返回书架 | 《书名》章数·字数 | 6 主模块平铺页签 | 皮肤切换 · 模型 · 记忆同步 · 回到稿纸
 */
import { useEffect, useState } from "react"
import { Outlet, useLocation, useNavigate } from "react-router-dom"
import { ArrowLeft, KeyRound, PenLine } from "lucide-react"
import { fetchNovel } from "@/api/client"
import type { Novel } from "@/api/types"
import { SKIN_OPTIONS } from "../../useSkin"
import { cn } from "@/lib/utils"

import { StudioTopTabs, activeNavKey, activeStudioTab } from "./AnalysisNav"
import { useWorldActions } from "./WorldActionsContext"

export function AnalysisLayout() {
  const location = useLocation()
  const navigate = useNavigate()
  const {
    onOpenChapter,
    onOpenApiKey,
    onGoBookshelf,
    skin,
    onSkinChange,
    lastChapter,
    embeddedInShell,
  } = useWorldActions()
  const [novel, setNovel] = useState<Novel | null>(null)

  // Extract novelId from the URL: /persons/191 → 191
  const segments = location.pathname.split("/").filter(Boolean)
  const novelId = segments.length >= 2 ? segments[1] : undefined
  const activeKey = novelId ? activeNavKey(location.pathname) : ""
  const activeTab = novelId ? activeStudioTab(location.pathname) : ""

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    fetchNovel(novelId)
      .then((data) => {
        if (!cancelled) setNovel(data)
      })
      .catch(() => {
        if (!cancelled) setNovel(null)
      })
    return () => {
      cancelled = true
    }
  }, [novelId])

  if (!novelId) return <Outlet />

  const handleNavigate = (path: string) => navigate(`${path}/${novelId}`)
  const handleBackBookshelf = () => {
    if (onGoBookshelf) onGoBookshelf()
    else navigate("/world")
  }

  const progressPct = Math.round((novel?.analysis_progress ?? 0) * 100)
  const isSynced = novel != null && novel.total_chapters > 0 && progressPct >= 100
  const metaLine = novel
    ? `${novel.total_chapters} 章${novel.total_words > 0 ? ` · ${novel.total_words.toLocaleString()} 字` : " · 设定集"}`
    : ""

  return (
    <div className="flex h-full flex-col bg-[var(--c-bg)]">
      {/* 50px 单行工作室顶栏 */}
      <header className="flex h-[50px] shrink-0 items-center justify-between gap-2 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-3 min-[1440px]:gap-3 min-[1440px]:px-4">
        {/* 左侧作品身份：← 书架 + 书名 + 体量 */}
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={handleBackBookshelf}
            title="返回世界观书架"
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 text-[12px] font-medium text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)] min-[1440px]:px-2.5"
          >
            <ArrowLeft size={13} />
            <span>书架</span>
          </button>

          <span className="h-4 w-px shrink-0 bg-[var(--c-border)]" aria-hidden="true" />

          <div className="flex min-w-0 items-baseline gap-2">
            <span
              className="font-display max-w-[116px] truncate text-[14px] font-bold text-[var(--c-text)] min-[1440px]:max-w-[152px] min-[1440px]:text-[15px] min-[1560px]:max-w-[190px]"
              title={novel?.title}
            >
              {novel?.title ?? "…"}
            </span>
            {metaLine && (
              <span className="hidden shrink-0 text-[11.5px] tabular-nums text-[var(--c-text-mute)] min-[1560px]:inline">
                {metaLine}
              </span>
            )}
          </div>
        </div>

        {/* 中央 6 模块主导航 */}
        <StudioTopTabs activeTab={activeTab} onNavigate={handleNavigate} />

        {/* 右侧：独立全屏时显示皮肤/模型 + 记忆同步 + 回到稿纸（主壳内侧栏已含皮肤与模型） */}
        <div className="flex shrink-0 items-center gap-1.5 min-[1440px]:gap-2">
          {!embeddedInShell && onSkinChange && (
            <div className="flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 py-1" aria-label="界面皮肤">
              {SKIN_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => onSkinChange(opt.value)}
                  title={opt.label}
                  aria-label={`切换到${opt.label}`}
                  aria-pressed={skin === opt.value}
                  className={cn(
                    "size-3.5 rounded-full border transition-transform",
                    skin === opt.value
                      ? "scale-110 border-[var(--c-brand)] ring-2 ring-[var(--c-brand)]/35"
                      : "border-[var(--c-border-strong)] hover:scale-105",
                  )}
                  style={{ background: opt.preview }}
                />
              ))}
            </div>
          )}

          {!embeddedInShell && onOpenApiKey && (
            <button
              type="button"
              onClick={onOpenApiKey}
              title="模型设置"
              aria-label="模型设置"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)]"
            >
              <KeyRound size={14} />
            </button>
          )}

          <button
            type="button"
            onClick={() => handleNavigate("/analysis")}
            title="打开记忆提取与同步控制台"
            className={cn(
              "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2 text-[11.5px] font-medium tabular-nums transition min-[1440px]:px-2.5",
              activeKey === "analysis"
                ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]"
                : isSynced
                  ? "border-success-200/80 bg-success-50/70 text-success-700 hover:border-success-300"
                  : "border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)] hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)]",
            )}
          >
            <span
              className={cn(
                "size-1.5 shrink-0 rounded-full",
                isSynced ? "bg-success-600" : "bg-[var(--c-brand)]",
              )}
            />
            <span>{isSynced ? "记忆已同步" : novel ? `同步 ${progressPct}%` : "记忆同步"}</span>
          </button>

          {onOpenChapter && (
            <button
              type="button"
              onClick={() => onOpenChapter(Number(novelId), lastChapter ?? 0)}
              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-brand-faint)] px-2.5 text-[12px] font-semibold text-[var(--c-brand-hover)] transition hover:border-[var(--c-brand)] min-[1440px]:gap-1.5 min-[1440px]:px-3"
            >
              <PenLine size={13} />
              <span>回到稿纸</span>
            </button>
          )}
        </div>
      </header>

      {/* 主工作区内容 */}
      <div className="min-h-0 min-w-0 flex-1 overflow-y-auto bg-[var(--c-bg)]">
        <Outlet />
      </div>
    </div>
  )
}
