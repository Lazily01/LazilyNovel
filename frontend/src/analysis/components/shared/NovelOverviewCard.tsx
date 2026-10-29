/**
 * NovelOverviewCard — collapsible overview card showing novel synopsis
 * and analysis statistics at the top of the Analysis page.
 */
import { useCallback, useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import {
  fetchNovelStats,
  generateSynopsis,
  updateSynopsis,
  type NovelStats,
} from "@/api/client"
import { novelPath } from "@/lib/novelPaths"
import { toast } from "sonner"

const ENTITY_STAT_ITEMS = [
  { key: "person", label: "人物", color: "text-blue-500", page: "encyclopedia" },
  { key: "location", label: "地点", color: "text-green-500", page: "encyclopedia" },
  { key: "item", label: "物品", color: "text-orange-500", page: "encyclopedia" },
  { key: "org", label: "组织", color: "text-purple-500", page: "factions" },
  { key: "concept", label: "概念", color: "text-gray-500", page: "encyclopedia" },
] as const

export function NovelOverviewCard({
  novelId,
}: {
  novelId: string
}) {
  const navigate = useNavigate()
  const [stats, setStats] = useState<NovelStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [synopsisEditing, setSynopsisEditing] = useState(false)
  const [synopsisText, setSynopsisText] = useState("")
  const [generating, setGenerating] = useState(false)
  const [generateError, setGenerateError] = useState("")

  useEffect(() => {
    setLoading(true)
    fetchNovelStats(novelId)
      .then((s) => {
        setStats(s)
        setSynopsisText(s.synopsis ?? "")
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [novelId])

  const handleGenerate = useCallback(async () => {
    setGenerating(true)
    setGenerateError("")
    try {
      const { synopsis } = await generateSynopsis(novelId)
      if (synopsis) {
        setSynopsisText(synopsis)
        setStats((prev) => prev ? { ...prev, synopsis } : prev)
      } else {
        setGenerateError("生成失败，请稍后重试或手动输入")
      }
    } catch (e) {
      setGenerateError(`生成失败：${e instanceof Error ? e.message : "网络错误"}`)
    } finally {
      setGenerating(false)
    }
  }, [novelId])

  const handleSaveSynopsis = useCallback(async () => {
    try {
      await updateSynopsis(novelId, synopsisText)
      setStats((prev) => prev ? { ...prev, synopsis: synopsisText } : prev)
      setSynopsisEditing(false)
    } catch {
      // 之前是 catch { /* ignore */ }：保存失败时编辑器停着不动、无任何提示，
      // 用户以为没点到，会反复点或直接放弃。
      toast.error("简介保存失败，请重试")
    }
  }, [novelId, synopsisText])

  const isAnalyzed = stats && stats.chapters.analyzed > 0

  if (loading) {
    return (
      <div className="mb-6 rounded-xl border border-stone-200/80 bg-[var(--c-surface)] p-5 animate-pulse">
        <div className="h-4 w-1/4 rounded bg-stone-100" />
        <div className="mt-3 h-4 w-2/3 rounded bg-stone-100" />
        <div className="mt-2 h-4 w-1/2 rounded bg-stone-100" />
      </div>
    )
  }

  if (!stats) return null

  return (
    <div className="mb-6 space-y-3">
      {/* 简介卡（设计稿 S2）：eyebrow + 点击编辑正文 */}
      <div className="rounded-xl border border-stone-200/80 bg-[var(--c-surface)] p-5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
            作品简介
          </span>
          {!synopsisEditing && (
            <span className="text-[11px] text-stone-400">点击编辑</span>
          )}
        </div>
        {synopsisEditing ? (
          <div className="mt-3 space-y-2">
            <textarea
              className="w-full rounded-lg border border-stone-200 bg-[var(--c-surface)] px-3 py-2 text-sm resize-none focus:outline-none focus:ring-2 focus:ring-emerald-200"
              rows={4}
              value={synopsisText}
              onChange={(e) => setSynopsisText(e.target.value)}
              placeholder="输入小说简介..."
            />
            <div className="flex gap-2 justify-end">
              <button
                className="text-xs text-stone-500 hover:text-stone-800"
                onClick={() => {
                  setSynopsisText(stats.synopsis ?? "")
                  setSynopsisEditing(false)
                }}
              >
                取消
              </button>
              <button
                className="text-xs font-medium text-emerald-700 hover:underline"
                onClick={handleSaveSynopsis}
              >
                保存
              </button>
            </div>
          </div>
        ) : synopsisText ? (
          <div
            className="mt-2.5 cursor-pointer text-[13.5px] leading-relaxed text-stone-600 transition-colors hover:text-stone-900"
            title="点击编辑"
            onClick={() => setSynopsisEditing(true)}
          >
            {synopsisText}
          </div>
        ) : isAnalyzed ? (
          <div className="mt-2.5 flex items-center gap-2">
            <button
              className="text-xs font-medium text-emerald-700 hover:underline disabled:opacity-50"
              onClick={handleGenerate}
              disabled={generating}
            >
              {generating ? "AI 生成中，请稍候..." : "生成小说简介"}
            </button>
            <span className="text-xs text-stone-400">或</span>
            <button
              className="text-xs text-stone-500 hover:text-stone-800"
              onClick={() => setSynopsisEditing(true)}
            >
              手动输入
            </button>
            {generateError && (
              <span className="text-xs text-red-500">{generateError}</span>
            )}
          </div>
        ) : (
          <p className="mt-2.5 text-xs text-stone-400">分析完成后可自动生成简介</p>
        )}
      </div>

      {/* 实体统计卡行（设计稿 S2）：衬线大数字 */}
      {isAnalyzed && (
        <div className="grid grid-cols-5 gap-3">
          {ENTITY_STAT_ITEMS.map(({ key, label, color, page }) => {
            const count = stats.entities[key as keyof typeof stats.entities] ?? 0
            return (
              <button
                key={key}
                className="rounded-xl border border-stone-200/80 bg-[var(--c-surface)] px-3 py-3.5 text-center transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-[0_10px_24px_-12px_rgba(24,39,32,0.14)]"
                onClick={() => navigate(novelPath(novelId, page))}
                title={`查看${label}`}
              >
                <div className={`font-display text-2xl font-bold tabular-nums ${color}`}>{count}</div>
                <div className="mt-1 text-[11px] uppercase tracking-wider text-stone-400">{label}</div>
              </button>
            )
          })}
        </div>
      )}

      {/* Analysis meta：只保留模型信息，耗时不再展示 */}
      {isAnalyzed && stats.llm_models.length > 0 && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 px-1 text-[11px] text-stone-400">
          <span>分析模型：{stats.llm_models.join(", ")}</span>
        </div>
      )}
    </div>
  )
}
