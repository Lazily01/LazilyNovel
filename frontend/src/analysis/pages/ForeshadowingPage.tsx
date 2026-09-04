import { useCallback, useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { Flag } from "lucide-react"
import { fetchForeshadowing, fetchNovel, type ForeshadowingItem } from "@/api/client"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"
import { PlanningSection, usePlanningAssets } from "../lib/planningAssets"
import { errorMessage } from "../../lib/errors";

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
  // 章节范围筛选（只显示埋设/回收章节落在范围内的伏笔）
  const [chapterStart, setChapterStart] = useState<number | null>(null)
  const [chapterEnd, setChapterEnd] = useState<number | null>(null)
  // 规划资产：故事圣经伏笔计划（建书时设定）与抽取事实对照
  const { bible } = usePlanningAssets(novelId)
  const planList = bible?.foreshadowing_plan ?? []

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    setError(null)
    trackEvent("view_foreshadowing")

    Promise.all([
      fetchForeshadowing(novelId, chapterStart ?? undefined, chapterEnd ?? undefined),
      fetchNovel(novelId).catch(() => null),
    ])
      .then(([res, novel]) => {
        if (cancelled) return
        setItems(res.foreshadowing)
        if (novel) setTotalChapters(novel.total_chapters)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err, "加载失败"))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd])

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

  // ── 回收节奏提醒：网文节奏经验值，隔章越久烂尾风险越高 ──
  const WARN_AGE = 8
  const URGENT_AGE = 15

  const rhythmOf = useCallback(
    (f: ForeshadowingItem): { level: "warn" | "urgent"; text: string } | null => {
      if (f.status !== "pending" || !totalChapters) return null
      // 设定类（来自圣经种子、正文还没埋）：提醒尽快落进正文
      if (f.first_chapter === 0) {
        return totalChapters >= 5
          ? { level: "warn", text: `已写 ${totalChapters} 章，仍停留在计划未埋设` }
          : null
      }
      const age = totalChapters - f.last_chapter
      if (age >= URGENT_AGE) return { level: "urgent", text: `已隔 ${age} 章未回收，警惕烂尾` }
      if (age >= WARN_AGE) return { level: "warn", text: `已隔 ${age} 章，考虑安排回收` }
      return null
    },
    [totalChapters],
  )

  const urgentList = useMemo(
    () => items.filter((f) => rhythmOf(f)?.level === "urgent"),
    [items, rhythmOf],
  )

  if (loading && items.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <p className="text-stone-400">正在整理伏笔…</p>
      </div>
    )
  }

  return (
    <div className="flex-1 overflow-auto">
      {/* 页头：eyebrow + 衬线标题 + 统计（warm-editorial） */}
      <div className="sticky top-0 z-10 shrink-0 border-b border-stone-100 bg-[var(--c-surface)] px-5 py-3.5 flex items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
            设定集 · 伏笔
          </div>
          <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">伏笔追踪</h1>
        </div>
        <span className="text-[11px] text-stone-500">
          共 <b className="font-display text-sm text-stone-900">{items.length}</b> 条
        </span>
      </div>

      <div className="max-w-3xl mx-auto p-6 space-y-5">
        {/* 回收节奏警示：有严重逾期伏笔时置顶提醒 */}
        {urgentList.length > 0 && (
          <div className="rounded-xl border border-red-200 bg-red-50/60 px-4 py-3">
            <p className="text-xs leading-relaxed text-red-700">
              ⏳ 有 <b>{urgentList.length}</b> 条伏笔已隔 {URGENT_AGE} 章以上未回收：
              {urgentList.slice(0, 3).map((f) => f.name).join("、")}
              {urgentList.length > 3 ? " 等" : ""}——再不安排回收容易烂尾。
            </p>
          </div>
        )}

        {/* 统计卡行（设计稿 S4）：待回收/已回收/已废弃 */}
        <div className="flex gap-2.5">
          {([
            { key: "pending", label: "待回收", numCls: "text-amber-600" },
            { key: "paid_off", label: "已回收", numCls: "text-emerald-700" },
            { key: "dropped", label: "已废弃", numCls: "text-stone-400" },
          ] as const).map((s) => (
            <button
              key={s.key}
              onClick={() => setStatusFilter(statusFilter === s.key ? "all" : s.key)}
              className={cn(
                "flex-1 rounded-xl border px-4 py-3 text-center transition-all",
                statusFilter === s.key
                  ? "border-emerald-300 bg-emerald-50/50"
                  : "border-stone-200/80 bg-[var(--c-surface)] hover:border-emerald-200",
              )}
            >
              <div className={cn("font-display text-2xl font-bold", s.numCls)}>{counts[s.key]}</div>
              <div className="mt-0.5 text-[10px] uppercase tracking-wider text-stone-400">{s.label}</div>
            </button>
          ))}
        </div>

        {/* 规划伏笔（故事圣经计划）：与下方抽取状态对照 */}
        {planList.length > 0 && (
          <PlanningSection title="规划伏笔（故事圣经计划）">
            <div className="space-y-2">
              {planList.map((f, i) => {
                // 逾期判定：已写章数到达/超过计划回收章
                const overdue = totalChapters > 0 && f.payoff_chapter != null && totalChapters >= f.payoff_chapter
                return (
                  <div key={i} className={cn(
                    "rounded-md border px-3 py-2",
                    overdue ? "border-red-200 bg-red-50/40" : "border-amber-200/60 bg-[var(--c-surface)]",
                  )}>
                    <div className="text-xs font-medium text-stone-800">{f.seed}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-stone-500">
                      <span>第{f.setup_chapter}章埋 → 第{f.payoff_chapter}章回收：{f.payoff}</span>
                      {overdue && (
                        <span className="flex-shrink-0 rounded-full bg-red-100 px-1.5 py-0.5 text-[10px] font-medium text-red-700">
                          已过回收点
                        </span>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </PlanningSection>
        )}

        {/* Filter + 章节范围筛选（warm-editorial） */}
        <div className="flex items-center gap-1.5">
          <span className="mr-1 text-[11px] font-semibold uppercase tracking-wider text-stone-400">筛选</span>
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
          <div className="ml-auto flex items-center gap-1.5 text-xs text-stone-500">
            <span className="text-[10px] uppercase tracking-wider text-stone-400">章节</span>
            <input
              type="number"
              min={1}
              value={chapterStart ?? ""}
              onChange={(e) => setChapterStart(e.target.value ? Number(e.target.value) : null)}
              placeholder="起"
              className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
            />
            <span className="text-stone-300">–</span>
            <input
              type="number"
              min={1}
              value={chapterEnd ?? ""}
              onChange={(e) => setChapterEnd(e.target.value ? Number(e.target.value) : null)}
              placeholder="止"
              className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
            />
            {(chapterStart || chapterEnd) && (
              <button
                onClick={() => { setChapterStart(null); setChapterEnd(null); }}
                className="text-stone-400 hover:text-rose-500 transition"
                title="清除章节筛选"
              >
                ✕
              </button>
            )}
          </div>
        </div>

        {error ? (
          <div className="flex flex-col items-center justify-center gap-2 py-14 text-red-500">
            <p className="text-xs">{error}</p>
          </div>
        ) : loading ? (
          <div className="flex items-center justify-center py-14 text-stone-400">
            <p className="text-xs">正在加载…</p>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2.5 py-14 text-stone-400">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
              <Flag size={20} strokeWidth={1.5} className="text-stone-300" />
            </div>
            <p className="text-xs">
              {items.length === 0
                ? "还没有提取到伏笔。完成章节分析后会自动整理到这里。"
                : "当前筛选无结果"}
            </p>
          </div>
        ) : (
          /* 时间轴布局（设计稿 S4）：左侧竖线 + 节点圆点 + 伏笔卡 */
          <div className="relative pl-7">
            {/* 时间轴线 */}
            <div className="absolute left-[7px] top-1.5 bottom-1.5 w-[1.5px] bg-stone-200" />
            <div className="space-y-3.5">
              {filtered.map((f) => {
                const cfg = STATUS_CONFIG[f.status] ?? STATUS_CONFIG.dropped
                const paid = f.status === "paid_off" || f.status === "dropped"
                const rhythm = rhythmOf(f)
                return (
                  <div key={f.name} className="relative">
                    {/* 节点圆点 */}
                    <span
                      className={cn(
                        "absolute -left-7 top-3.5 h-[9px] w-[9px] rounded-full border-2 bg-[var(--c-surface)]",
                        paid ? "border-stone-300" : "border-[var(--c-brand)]",
                      )}
                    />
                    <div className="rounded-xl border border-stone-200/80 bg-[var(--c-surface)] p-4 transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-[0_10px_24px_-12px_rgba(24,39,32,0.14)]">
                      <div className="flex items-center gap-2">
                        <span className={cn("rounded-full px-2 py-0.5 text-[10px] font-medium", cfg.bg, cfg.color)}>
                          {cfg.label}
                        </span>
                        <span className="font-display text-[15px] font-bold text-stone-900">{f.name}</span>
                        {rhythm && (
                          <span className={cn(
                            "rounded-full px-2 py-0.5 text-[10px] font-medium",
                            rhythm.level === "urgent" ? "bg-red-50 text-red-700" : "bg-amber-50 text-amber-700",
                          )}>
                            ⏳ {rhythm.text}
                          </span>
                        )}
                        <span className="ml-auto flex-shrink-0 text-[10px] text-stone-400">
                          {f.first_chapter === 0 ? (
                            <span className="rounded-full bg-amber-50 px-1.5 py-0.5 text-amber-700">设定</span>
                          ) : (
                            <>
                              第{f.first_chapter}章{f.last_chapter !== f.first_chapter ? ` - ${f.last_chapter}章` : ""}
                              {ageText(f.last_chapter) && !rhythm && <span className="ml-1">· {ageText(f.last_chapter)}</span>}
                            </>
                          )}
                        </span>
                      </div>
                      {f.content && <p className="mt-2 text-[13px] leading-relaxed text-stone-600">{f.content}</p>}
                      {f.related.length > 0 && (
                        <p className="mt-2 text-xs text-stone-400">
                          关联：{f.related.slice(0, 6).join("、")}
                        </p>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
