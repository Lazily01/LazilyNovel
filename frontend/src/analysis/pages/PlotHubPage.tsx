import { useEffect, useMemo, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { Loader2, Network, Rows3, Search } from "lucide-react"
import {
  fetchForeshadowing,
  fetchLocationConflicts,
  fetchTimelineData,
  type ForeshadowingItem,
} from "../api/client"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useTimelineStore } from "../stores/timelineStore"
import PlotSwimlane, { type SwimEvent } from "./plotHub/PlotSwimlane"
import { cn } from "../lib/utils"

/**
 * 剧情工作台：伏笔 + 一致性冲突 + 时间线三合一（替代 Foreshadowing/Conflicts/Timeline 三个旧页）。
 *
 * 中栏多 tab：① 泳道时间线（老 TimelinePage 原样迁入，embedded 模式）；
 * ② 伏笔山脉（剧情强度山脊 + 伏笔弧线 + 章回手卷——泳道没有的「伏笔跨度」视角）。
 * 一致性冲突不设 tab：左栏列表 + 泳道红标（数量天然少）。
 * 交互三规则：类型 chip=筛选图层；点事件=弹窗下钻；点伏笔=右栏档案+山脉高亮。
 */
type ViewMode = "swim" | "ridge"

/** 地点一致性冲突：一个地点可能同时有多条（后端返回 dict[name] -> list）。 */
type LocationConflict = { type: string; severity: string; description: string; chapters: number[] }
const SEVERITY_RANK: Record<string, number> = { 严重: 0, 一般: 1, 提示: 2 }
const severityRank = (s: string) => SEVERITY_RANK[s] ?? 1

/** 章节范围文案：单章不写破折号。 */
function chapterRange(chs: number[] = []): string {
  if (chs.length === 0) return "—"
  const a = Math.min(...chs)
  const b = Math.max(...chs)
  return a === b ? `${a}` : `${a}–${b}`
}

/**
 * 视图 tab。两个分支（泳道全宽 / 山脉三栏）各自 early return，tab 必须共用一份实现：
 * 上一版两处各写一遍，泳道那份把选中态写死成「泳道恒选中」，既让 tsc 报出
 * `view === "swim"` 恒假的死比较，真到山脉视图时也容易再漂移。
 */
function ViewTabs({ view, onSwitch }: { view: ViewMode; onSwitch: (v: ViewMode) => void }) {
  return (
    <div className="wb-tabs" role="tablist" aria-label="剧情视图">
      <button role="tab" aria-selected={view === "swim"} className={cn("wb-tab", view === "swim" && "on")} onClick={() => onSwitch("swim")}>
        <Network size={12} /> 泳道时间线
      </button>
      <button role="tab" aria-selected={view === "ridge"} className={cn("wb-tab", view === "ridge" && "on")} onClick={() => onSwitch("ridge")}>
        <Rows3 size={12} /> 伏笔山脉
      </button>
    </div>
  )
}

type TimelineEvent = {
  chapter: number
  summary: string
  type: string
  is_major?: boolean
  emotional_tone?: string
  participants?: string[]
  location?: string
}

const TONE_COLORS: Record<string, string> = {
  紧张: "#c2554d", 危急: "#b45309", 悲壮: "#8a5a44", 焦急: "#c2884d",
  悲伤: "#7c8ba1", 压抑: "#a89e86", 隐忍: "#b0a488", 苍凉: "#6b6557",
  温情: "#3f9e7d", 悲悯: "#8f9a6b",
}
const spineColor = (tone?: string) => (tone && TONE_COLORS[tone]) || "#d6cbb2"
const CN_NUM = ["零","一","二","三","四","五","六","七","八","九","十","十一","十二","十三","十四","十五","十六","十七","十八","十九","二十","廿一","廿二","廿三","廿四","廿五","廿六","廿七","廿八","廿九","三十"]
const hui = (ch: number) => `第${CN_NUM[ch] || ch}回`

export default function PlotHubPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const {
    chapterStart, chapterEnd, analyzedLast,
    setAnalyzedRange, resetForNovel,
  } = useChapterRangeStore()

  const [foreshadows, setForeshadows] = useState<ForeshadowingItem[]>([])
  const [conflicts, setConflicts] = useState<Record<string, LocationConflict[]>>({})
  const [events, setEvents] = useState<TimelineEvent[]>([])
  const [swimlanes, setSwimlanes] = useState<Record<string, string[]>>({})
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  const [view, setView] = useState<ViewMode>("swim")
  const [search, setSearch] = useState("")
  const [statusFilter, setStatusFilter] = useState<"all" | "pending" | "paid_off">("all")
  const [selectedFs, setSelectedFs] = useState<string | null>(null)
  /** 左栏展开中冲突的地点名（点一下就地看全部冲突，不再点了没反应） */
  const [openConflict, setOpenConflict] = useState<string | null>(null)
  const [modalEvents, setModalEvents] = useState<{ ch: number; evs: TimelineEvent[] } | null>(null)
  const setSpanHighlight = useTimelineStore((st) => st.setSpanHighlight)
  const spanHighlight = useTimelineStore((st) => st.spanHighlight)

  useEffect(() => { resetForNovel(novelId ?? "") }, [novelId, resetForNovel])

  /** 选伏笔：右栏档案 + 山脉弧线 + 泳道跨度罩层三处联动 */
  const pickForeshadow = (name: string | null) => {
    setSelectedFs(name)
    const f = name ? foreshadows.find((x) => x.name === name) : null
    setSpanHighlight(f ? { first_chapter: f.first_chapter, last_chapter: f.last_chapter, name: f.name } : null)
  }

  // ── 取数：伏笔/冲突按书一次；时间线按章节范围（山脉用，泳道组件自取） ──
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setInitialLoading(true)
    setInitialError(null)
    void Promise.allSettled([
      fetchForeshadowing(novelId),
      fetchLocationConflicts(novelId),
      fetchTimelineData(novelId, chapterStart, chapterEnd),
    ]).then(([fs, cf, tl]) => {
      if (cancelled) return
      if (fs.status === "fulfilled") setForeshadows(fs.value.foreshadowing)
      if (cf.status === "fulfilled") setConflicts(cf.value)
      if (tl.status === "fulfilled") {
        const data = tl.value as { events?: TimelineEvent[]; swimlanes?: Record<string, string[]>; analyzed_range?: [number, number] }
        setEvents(data.events ?? [])
        setSwimlanes(data.swimlanes ?? {})
        if (data.analyzed_range && data.analyzed_range[0] > 0) {
          setAnalyzedRange(data.analyzed_range[0], data.analyzed_range[1])
        }
      }
      setInitialLoading(false)
    })
    return () => { cancelled = true }
  }, [novelId, chapterStart, chapterEnd, setAnalyzedRange])

  const chapterCount = useMemo(() => {
    const fromEvents = events.reduce((m, e) => Math.max(m, e.chapter), 0)
    return analyzedLast || fromEvents || chapterEnd || 1
  }, [events, analyzedLast, chapterEnd])

  /** 剧情强度：每章事件量加权（重大事件权重高）——山脉的高度 */
  const intensity = useMemo(() => {
    const arr = Array.from({ length: chapterCount }, () => 1)
    for (const e of events) {
      arr[e.chapter - 1] = (arr[e.chapter - 1] ?? 1) + (e.is_major ? 2.5 : 0.6)
    }
    return arr
  }, [events, chapterCount])

  /** 山峰：有重大事件的章 */
  const peaks = useMemo(() => {
    const byCh = new Map<number, TimelineEvent[]>()
    for (const e of events) {
      if (!e.is_major) continue
      if (!byCh.has(e.chapter)) byCh.set(e.chapter, [])
      byCh.get(e.chapter)!.push(e)
    }
    return [...byCh.entries()]
      .sort((a, b) => intensity[b[0] - 1] - intensity[a[0] - 1])
      .slice(0, 6)
      .sort((a, b) => a[0] - b[0])
      .map(([ch, evs]) => ({ ch, label: (evs[0].summary || "").slice(0, 8) }))
  }, [events, intensity])

  /** 弧线：选中的必画；未选中时画跨度最长的 6 条（50 条全画会糊） */
  const visibleArcs = useMemo(() => {
    if (selectedFs) {
      const sel = foreshadows.find((f) => f.name === selectedFs)
      return sel ? [sel] : []
    }
    return [...foreshadows]
      .sort((a, b) => (b.last_chapter - b.first_chapter) - (a.last_chapter - a.first_chapter))
      .slice(0, 6)
  }, [foreshadows, selectedFs])

  const filteredFs = useMemo(() => {
    const q = search.trim().toLowerCase()
    return foreshadows.filter((f) => {
      if (statusFilter !== "all" && f.status !== statusFilter) return false
      if (q && !f.name.toLowerCase().includes(q) && !f.content.toLowerCase().includes(q)) return false
      return true
    })
  }, [foreshadows, statusFilter, search])

  const selected = selectedFs ? foreshadows.find((f) => f.name === selectedFs) ?? null : null
  const conflictList = Object.entries(conflicts)

  if (initialLoading) {
    return <div className="flex h-64 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }
  if (initialError) {
    return <div className="flex h-64 items-center justify-center text-sm text-stone-400">{initialError}</div>
  }

  // 本章事件弹窗：两个视图分支共用（泳道全宽分支早期 return，弹窗必须独立于布局存在）
  const eventModal = modalEvents ? (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-6" onClick={() => setModalEvents(null)}>
      <div className="max-h-[80vh] w-full max-w-xl overflow-y-auto rounded-xl border border-stone-200 bg-white p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center gap-3">
          <span className="rounded-full bg-[var(--c-brand-faint)] px-3 py-0.5 font-display text-[13px] font-semibold text-emerald-700">{hui(modalEvents.ch)}</span>
          <h3 className="font-display text-[16px] font-bold text-stone-900">本章 {modalEvents.evs.length} 件事</h3>
        </div>
        <div>
          {modalEvents.evs.map((e, i) => (
            <div key={i} className="border-b border-dashed border-stone-200 py-2.5 last:border-none">
              <p className="text-[13px] leading-relaxed text-stone-700">
                {e.is_major && <span className="mr-1.5 rounded bg-amber-100 px-1.5 py-px text-[11px] text-amber-700">重大</span>}
                {e.summary}
              </p>
              <p className="mt-1 text-[11px] text-stone-400">
                {e.type}{e.emotional_tone ? ` · ${e.emotional_tone}` : ""}{e.location ? ` · ${e.location}` : ""}
                {e.participants?.length ? ` · ${e.participants.join("、")}` : ""}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-4 flex justify-end">
          <button onClick={() => setModalEvents(null)} className="rounded-lg border border-stone-200 px-3 py-1.5 text-xs text-stone-600 transition hover:bg-stone-50">关闭</button>
        </div>
      </div>
    </div>
  ) : null

  // 泳道时间线按全页宽设计：该 tab 独占整卡（自带人物选择与工具栏），不塞三栏
  if (view === "swim") {
    return (
      <div className="flex h-[calc(100vh-130px)] min-h-[520px] flex-col gap-3 p-3">
        <header className="flex shrink-0 flex-wrap items-center gap-3">
          <ViewTabs view={view} onSwitch={setView} />
          <p className="text-[11px] text-stone-400">伏笔 {foreshadows.length} 条 · 冲突 {conflictList.length} 条 · 切「伏笔山脉」看跨度视角</p>
        </header>
        <main className="wb-card min-h-0 flex-1 overflow-hidden">
          <PlotSwimlane
            events={events as unknown as SwimEvent[]}
            swimlanes={swimlanes}
            span={spanHighlight}
            onOpenEvent={(ev) => setModalEvents({ ch: ev.chapter, evs: [ev] })}
          />
        </main>
        {eventModal}
      </div>
    )
  }

  return (
    <div className="flex h-[calc(100vh-130px)] min-h-[520px] flex-col gap-3 p-3">
      {/* 头部：视图 tab + 章节范围 + 搜索 */}
      <header className="flex shrink-0 flex-wrap items-center gap-3">
        <ViewTabs view={view} onSwitch={setView} />
        <p className="text-[11px] text-stone-400">第 {chapterStart}–{chapterEnd} 章 · 伏笔 {foreshadows.length} 条 · 冲突 {conflictList.length} 条</p>
        <label className="ml-auto flex w-56 items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 focus-within:ring-2 focus-within:ring-emerald-600/30">
          <Search size={13} className="shrink-0 text-stone-400" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索伏笔…"
            aria-label="搜索伏笔"
            className="w-full bg-transparent text-xs text-stone-800 outline-none placeholder:text-stone-400"
          />
        </label>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-[250px_minmax(0,1fr)_330px] gap-3">
        {/* ═══ 左：伏笔 + 冲突 ═══ */}
        <nav className="wb-card wb-card--scroll flex min-h-0 flex-col" aria-label="线索列表">
          <p className="wb-flabel shrink-0 px-3 pb-1.5 pt-3">伏笔<span className="float-right text-[11px] text-stone-400">{foreshadows.length} 条</span></p>
          <div className="flex shrink-0 flex-wrap gap-1.5 px-3 pb-2">
            {([["all", "全部"], ["pending", "待回收"], ["paid_off", "已回收"]] as const).map(([v, label]) => (
              <button
                key={v}
                onClick={() => setStatusFilter(v)}
                className={cn(
                  "rounded-full border px-2 py-0.5 text-[11px] transition",
                  statusFilter === v
                    ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700"
                    : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
            {filteredFs.map((f) => (
              <button
                key={f.name}
                onClick={() => pickForeshadow(f.name)}
                className={cn(
                  "block w-full rounded-lg px-2 py-2 text-left transition hover:bg-[var(--c-surface-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30",
                  selectedFs === f.name && "bg-[var(--c-brand-faint)]",
                )}
              >
                <span className="flex items-center gap-2">
                  <span className={cn("min-w-0 flex-1 truncate text-[13px] font-semibold", selectedFs === f.name ? "text-emerald-700" : "text-stone-800")}>{f.name}</span>
                  <span className={cn("shrink-0 rounded-full px-2 py-px text-[11px]", f.status === "paid_off" ? "bg-[var(--c-brand-faint)] text-emerald-700" : "bg-amber-100 text-amber-700")}>
                    {f.status === "paid_off" ? "已回收" : f.status === "dropped" ? "已废弃" : "待回收"}
                  </span>
                </span>
                <span className="mt-0.5 block truncate text-[11px] text-stone-400">
                  第 {f.first_chapter}–{f.last_chapter} 章 · {f.related.slice(0, 3).join("、")}{f.related.length > 3 ? " 等" : ""}
                </span>
              </button>
            ))}
            {filteredFs.length === 0 && <p className="px-2 py-3 text-xs text-stone-400">没有匹配的伏笔</p>}
          </div>

          <p className="wb-flabel shrink-0 border-t border-dashed border-[var(--c-border)] px-3 pb-1.5 pt-3">一致性冲突<span className="float-right text-[11px] text-stone-400">{conflictList.length} 条</span></p>
          <div className="shrink-0 px-3 pb-3">
            {conflictList.length === 0 ? (
              <p className="rounded-lg border border-dashed border-[var(--c-border)] px-3 py-2 text-[11px] leading-relaxed text-stone-400">
                本书暂未发现人物、时间与设定的冲突。写完新章节后从总概「现在要处理」运行一致性检查。
              </p>
            ) : (
              conflictList.map(([name, list]) => {
                const worst = [...list].sort((a, b) => severityRank(a.severity) - severityRank(b.severity))[0]
                const open = openConflict === name
                return (
                  <div key={name} className="mt-1">
                    <button
                      onClick={() => setOpenConflict(open ? null : name)}
                      aria-expanded={open}
                      className="block w-full rounded-lg border border-[var(--c-border)] px-2.5 py-1.5 text-left transition hover:border-[var(--c-danger)]"
                    >
                      <span className="block truncate text-xs font-semibold text-stone-800">
                        {name}
                        {list.length > 1 && (
                          <span className="ml-1 text-[11px] font-normal text-stone-400">{list.length} 条</span>
                        )}
                      </span>
                      <span className="block truncate text-[10.5px] text-stone-400">
                        {worst.severity} · {worst.type} · 第 {chapterRange(worst.chapters)} 章
                      </span>
                    </button>
                    {open && (
                      <div className="mt-1 space-y-1.5 rounded-lg border border-dashed border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-2">
                        {list.map((c, i) => (
                          <div key={i} className="text-[11px] leading-relaxed">
                            <span className="font-semibold text-stone-700">{c.severity} · {c.type}</span>
                            <span className="text-stone-400"> · 第 {chapterRange(c.chapters)} 章</span>
                            <p className="text-stone-500">{c.description}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </nav>

        {/* ═══ 中：多 tab 主视图 ═══ */}
        <main className="wb-card relative min-h-0 overflow-hidden">
          <div className="flex h-full flex-col">
              <div className="shrink-0 px-4 pt-3">
                <p className="font-display text-[15px] font-semibold" style={{ color: "rgba(82,77,63,0.9)" }}>
                  剧情山脉
                </p>
                <p className="text-[11px] text-stone-400">
                  山高 = 剧情强度 · 山峰 = 重大事件 · 弧线 = 伏笔（绿 已回收 / 琥珀 待回收）{selectedFs ? ` · 已选：${selectedFs}` : ""}
                </p>
              </div>
              <div className="shrink-0 px-4">
                <RidgeChart
                  intensity={intensity}
                  peaks={peaks}
                  arcs={visibleArcs}
                  selected={selectedFs}
                  onSelectArc={(name) => pickForeshadow(name)}
                  onOpenChapter={(ch) => {
                    const evs = events.filter((e) => e.chapter === ch)
                    if (evs.length) setModalEvents({ ch, evs })
                  }}
                />
              </div>
              <div className="wb-card--scroll min-h-0 flex-1 overflow-y-auto px-4 pb-4">
                <ChapterStream
                  events={events}
                  highlight={selected ? { first: selected.first_chapter, last: selected.last_chapter } : null}
                  onOpenChapter={(ch, evs) => setModalEvents({ ch, evs })}
                />
              </div>
            </div>
        </main>

        {/* ═══ 右：伏笔详情 ═══ */}
        <aside className="wb-card wb-card--scroll min-h-0 px-4 py-3.5" aria-label="伏笔详情">
          {selected ? (
            <>
              <h2 className="inline-block font-display text-[18px] font-bold text-stone-900">{selected.name}</h2>
              <span className={cn("ml-2 rounded-full px-2 py-0.5 align-[2px] text-[11px]", selected.status === "paid_off" ? "bg-[var(--c-brand-faint)] text-emerald-700" : "bg-amber-100 text-amber-700")}>
                {selected.status === "paid_off" ? "已回收" : selected.status === "dropped" ? "已废弃" : "待回收"}
              </span>
              <div className="mt-3 space-y-1 text-xs leading-relaxed">
                <p className="flex gap-2">
                  <span className="w-8 shrink-0 text-stone-400">跨度</span>
                  <span className="text-stone-600">
                    第 {selected.first_chapter} 章 埋设{selected.status === "paid_off" ? ` → 第 ${selected.last_chapter} 章 回收` : "（尚未回收）"} · 横跨 {selected.last_chapter - selected.first_chapter + 1} 章
                  </span>
                </p>
                <p className="flex gap-2">
                  <span className="w-8 shrink-0 text-stone-400">提及</span>
                  <span className="tabular-nums text-stone-600">{selected.chapter_count} 次 · {selected.related.length} 位相关人物</span>
                </p>
              </div>
              <p className="quote mt-3">{selected.content}</p>
              {selected.related.length > 0 && (
                <>
                  <p className="mt-4 flex items-center gap-1.5 text-[12px] font-semibold text-emerald-700">
                    <span className="size-1 rounded-full bg-[var(--c-brand)]" />
                    相关人物
                    <span className="ml-auto text-[11px] font-normal text-stone-400">点击跳人物档案</span>
                  </p>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {selected.related.map((r) => (
                      <button
                        key={r}
                        onClick={() => navigate(`/persons/${novelId}`)}
                        className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-0.5 text-[11px] text-stone-600 transition hover:border-[var(--c-brand)] hover:text-emerald-700"
                      >
                        {r}
                      </button>
                    ))}
                  </div>
                </>
              )}
              <p className="mt-4 flex items-center gap-1.5 text-[12px] font-semibold text-emerald-700">
                <span className="size-1 rounded-full bg-[var(--c-brand)]" />
                在山脉上
              </p>
              <p className="kv">
                <span className="k">弧线</span>
                <span className="text-stone-500">山脚下这条{selected.status === "paid_off" ? "绿色" : "琥珀色"}弧线即本条伏笔，切到「泳道时间线」可看跨度内的人物活动。</span>
              </p>
            </>
          ) : (
            <p className="text-xs leading-relaxed text-stone-400">
              在左侧选择一条伏笔：山脉会高亮它的弧线，手卷中标出跨度内章节，这里显示它的档案。
            </p>
          )}
        </aside>
      </div>

      {eventModal}
    </div>
  )
}

// ─── 山脉图（强度山脊 + 峰旗 + 伏笔弧线） ──────────────────────────────────
function RidgeChart({ intensity, peaks, arcs, selected, onSelectArc, onOpenChapter }: {
  intensity: number[]
  peaks: { ch: number; label: string }[]
  arcs: ForeshadowingItem[]
  selected: string | null
  onSelectArc: (name: string) => void
  onOpenChapter: (ch: number) => void
}) {
  const W = 1000, H = 190, base = 148, top = 22
  const n = intensity.length || 1
  const x = (ch: number) => (ch - 0.5) / n * W
  const y = (v: number) => base - (v / 10) * (base - top)
  const maxV = Math.max(...intensity, 6)
  const smooth = () => {
    let d = `M 0 ${base} L ${x(1)} ${y((intensity[0] / maxV) * 10)}`
    for (let i = 1; i < n; i++) {
      d += ` Q ${(x(i) + x(i + 1)) / 2} ${(y((intensity[i - 1] / maxV) * 10) + y((intensity[i] / maxV) * 10)) / 2} ${x(i + 1)} ${y((intensity[i] / maxV) * 10)}`
    }
    return d + ` L ${W} ${base} Z`
  }
  return (
    <svg className="block w-full" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="剧情强度山脉">
      <defs>
        <linearGradient id="plot-ink" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#524d3f" stopOpacity="0.4" />
          <stop offset="100%" stopColor="#524d3f" stopOpacity="0.05" />
        </linearGradient>
      </defs>
      <line x1="0" y1={base} x2={W} y2={base} stroke="#d6cbb2" strokeWidth="1.5" />
      <path d={smooth()} fill="url(#plot-ink)" stroke="#524d3f" strokeWidth="1.5" />
      {/* 伏笔弧线 */}
      {arcs.map((f, i) => {
        const x1 = x(f.first_chapter), x2 = x(f.last_chapter)
        const dip = 16 + (i % 6) * 9
        const color = f.status === "paid_off" ? "#0d9488" : "#b45309"
        const isSel = f.name === selected
        return (
          <g key={f.name} className="cursor-pointer" onClick={() => onSelectArc(f.name)}>
            <path d={`M ${x1} ${base + 4} Q ${(x1 + x2) / 2} ${base + dip + 14} ${x2} ${base + 4}`} fill="none" stroke={color} strokeWidth={isSel ? 3 : 1.4} opacity={isSel ? 1 : 0.55} />
            <path d={`M ${x1} ${base + 4} Q ${(x1 + x2) / 2} ${base + dip + 14} ${x2} ${base + 4}`} fill="none" stroke="transparent" strokeWidth="14" />
            {isSel && (
              <text x={(x1 + x2) / 2} y={base + dip + 24} textAnchor="middle" fontSize="10" fill={color} fontFamily="var(--font-sans)">
                {f.name} · 已选中
              </text>
            )}
          </g>
        )
      })}
      {/* 峰旗 */}
      {peaks.map((p) => {
        const px = x(p.ch), py = y((intensity[p.ch - 1] / maxV) * 10)
        return (
          <g key={p.ch} className="cursor-pointer" onClick={() => onOpenChapter(p.ch)}>
            <line x1={px} y1={py - 6} x2={px} y2={py - 24} stroke="#a89e86" strokeWidth="1" />
            <circle cx={px} cy={py - 28} r="3.5" fill="#fdfcf7" stroke="#5a3a1e" strokeWidth="1.5" />
            <text x={px} y={py - 34} textAnchor="middle" fontSize="10.5" fill="#524d3f" fontFamily="var(--font-display)">{p.label}</text>
          </g>
        )
      })}
    </svg>
  )
}

// ─── 章回手卷（重大章 = 章回卡；平静章 = 细语线） ───────────────────────────
function ChapterStream({ events, highlight, onOpenChapter }: {
  events: TimelineEvent[]
  highlight: { first: number; last: number } | null
  onOpenChapter: (ch: number, evs: TimelineEvent[]) => void
}) {
  const byCh = useMemo(() => {
    const m = new Map<number, TimelineEvent[]>()
    for (const e of events) {
      if (!m.has(e.chapter)) m.set(e.chapter, [])
      m.get(e.chapter)!.push(e)
    }
    return m
  }, [events])
  const maxCh = useMemo(() => events.reduce((m, e) => Math.max(m, e.chapter), 1), [events])
  const inHighlight = (ch: number) => highlight && ch >= highlight.first && ch <= highlight.last

  const rows: React.ReactNode[] = []
  let quiet: number[] = []
  const flush = () => {
    if (!quiet.length) return
    const from = quiet[0], to = quiet[quiet.length - 1]
    rows.push(
      <div key={`q-${from}`} className="flex h-7 items-center gap-2.5 px-1 text-[10.5px] text-stone-400">
        <span className="h-px flex-1 bg-[var(--c-border)] opacity-60" />
        <span className="font-display tracking-[0.08em]">{hui(from)}{to !== from ? ` — ${hui(to)}` : ""} · 平静</span>
        <span className="h-px flex-1 bg-[var(--c-border)] opacity-60" />
      </div>,
    )
    quiet = []
  }

  for (let ch = 1; ch <= maxCh; ch++) {
    const evs = byCh.get(ch)
    if (!evs) { quiet.push(ch); continue }
    flush()
    const major = evs.find((e) => e.is_major) ?? evs[0]
    rows.push(
      <button
        key={ch}
        onClick={() => onOpenChapter(ch, evs)}
        className={cn(
          "relative mt-1.5 block w-full rounded-[10px] border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5 text-left shadow-sm transition hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600/30",
          inHighlight(ch) && "border-amber-300 bg-amber-50/40",
        )}
      >
        <span className="absolute bottom-2.5 left-0 top-2.5 w-[3px] rounded-r" style={{ background: spineColor(evs[0].emotional_tone) }} />
        <span className="flex items-center gap-2.5">
          <span className="font-display text-[14px] font-semibold text-stone-900">{hui(ch)}</span>
          <span className="min-w-0 flex-1 truncate font-display text-[13.5px] text-stone-700">{major.summary}</span>
          {evs.length > 1 && <span className="shrink-0 rounded border border-stone-300 px-1.5 text-[11px] text-stone-500">{evs.length} 件事</span>}
          {evs[0].emotional_tone && <span className={cn("shrink-0 rounded border px-1.5 text-[11px]", ["紧张","危急"].includes(evs[0].emotional_tone) ? "border-red-300 text-red-700" : "border-amber-300 text-amber-700")}>{evs[0].emotional_tone}</span>}
          {inHighlight(ch) && <span className="shrink-0 rounded border border-amber-400 px-1.5 text-[11px] text-amber-700">伏笔线内</span>}
        </span>
      </button>,
    )
  }
  flush()
  return <>{rows}</>
}
