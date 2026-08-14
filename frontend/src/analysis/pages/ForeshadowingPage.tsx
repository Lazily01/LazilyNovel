import { useCallback, useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { fetchForeshadowing, fetchNovel, type ForeshadowingItem } from "@/api/client"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"

const STATUS_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  pending: { label: "待回收", color: "text-amber-700", bg: "bg-amber-50 dark:bg-amber-950/30" },
  paid_off: { label: "已回收", color: "text-emerald-700", bg: "bg-emerald-50 dark:bg-emerald-950/30" },
  dropped: { label: "已废弃", color: "text-stone-500", bg: "bg-stone-100 dark:bg-stone-800" },
}

type StatusFilter = "all" | "pending" | "paid_off" | "dropped"

export default function ForeshadowingPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [items, setItems] = useState<ForeshadowingItem[]>([])
  const [totalChapters, setTotalChapters] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all")

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    trackEvent("view_foreshadowing")

    Promise.all([fetchForeshadowing(novelId), fetchNovel(novelId).catch(() => null)])
      .then(([res, novel]) => {
        if (cancelled) return
        setItems(res.foreshadowing)
        if (novel) setTotalChapters(novel.total_chapters)
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载失败")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => { cancelled = true }
  }, [novelId])

  const filtered = useMemo(() => {
    if (statusFilter === "all") return items
    return items.filter((f) => f.status === statusFilter)
  }, [items, statusFilter])

  const counts = useMemo(() => {
    const c = { pending: 0, paid_off: 0, dropped: 0 }
    for (const f of items) if (f.status in c) c[f.status as keyof typeof c]++
    return c
  }, [items])

  const ageText = useCallback((lastChapter: number) => {
    if (!totalChapters) return null
    const age = totalChapters - lastChapter
    if (age <= 0) return "本章/最新"
    return `隔 ${age} 章`
  }, [totalChapters])

  if (loading) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <p className="text-muted-foreground">正在整理伏笔...</p>
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <p className="text-red-500">{error}</p>
      </div>
    )
  }

  return (
    <div className="flex-1 overflow-auto">
      <div className="max-w-3xl mx-auto p-6 space-y-4">
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-medium">伏笔追踪</h1>
          <span className="text-xs text-muted-foreground">共 {items.length} 条</span>
        </div>

        {/* Summary */}
        <div className="flex items-center gap-3">
          {(["pending", "paid_off", "dropped"] as const).map((s) =>
            counts[s] > 0 ? (
              <span key={s} className={cn("text-xs px-2 py-1 rounded", STATUS_CONFIG[s].bg, STATUS_CONFIG[s].color)}>
                {STATUS_CONFIG[s].label}: {counts[s]}
              </span>
            ) : null,
          )}
        </div>

        {/* Filter */}
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground">筛选</span>
          {(["all", "pending", "paid_off", "dropped"] as StatusFilter[]).map((f) => (
            <Button
              key={f}
              variant={statusFilter === f ? "default" : "outline"}
              size="xs"
              onClick={() => setStatusFilter(f)}
            >
              {f === "all" ? "全部" : STATUS_CONFIG[f]?.label ?? f}
            </Button>
          ))}
        </div>

        {filtered.length === 0 ? (
          <div className="text-center py-12">
            <p className="text-muted-foreground">
              {items.length === 0
                ? "还没有提取到伏笔。重新分析后会自动整理。"
                : "当前筛选无结果"}
            </p>
          </div>
        ) : (
          <div className="space-y-2">
            {filtered.map((f) => {
              const cfg = STATUS_CONFIG[f.status] ?? STATUS_CONFIG.dropped
              return (
                <div key={f.name} className="border rounded-lg p-3 space-y-1.5">
                  <div className="flex items-center gap-2">
                    <span className={cn("text-[10px] px-1.5 py-0.5 rounded font-medium", cfg.bg, cfg.color)}>
                      {cfg.label}
                    </span>
                    <span className="text-sm font-medium">{f.name}</span>
                    <span className="text-[10px] text-muted-foreground ml-auto flex-shrink-0">
                      第{f.first_chapter}章{f.last_chapter !== f.first_chapter ? ` - ${f.last_chapter}章` : ""}
                      {ageText(f.last_chapter) && <span className="ml-1">· {ageText(f.last_chapter)}</span>}
                    </span>
                  </div>
                  {f.content && <p className="text-sm leading-relaxed text-muted-foreground">{f.content}</p>}
                  {f.related.length > 0 && (
                    <p className="text-xs text-muted-foreground">
                      关联：{f.related.slice(0, 6).join("、")}
                    </p>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
