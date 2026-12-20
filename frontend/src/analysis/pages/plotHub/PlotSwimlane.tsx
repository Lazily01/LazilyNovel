import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Search } from "lucide-react"
import { cn } from "../../lib/utils"

/**
 * PlotSwimlane — 剧情工作台的泳道时间线（2026-09-14 重写，替代嵌入的旧 TimelinePage）。
 *
 * 与旧页的差异：按工作台设计语言重写——无独立大标题（tab 名即身份）、
 * 筛选 chips 用 hub token、内置伏笔跨度罩层（timelineStore.spanHighlight，
 * 随缩放平移联动）。保留旧页的成熟语义：泳道=角色（swimlanes 事件 ID 映射）、
 * 点颜色=事件类型、点大小=重要度、人物勾选、缩放平移。
 */

export interface SwimEvent {
  id: string
  chapter: number
  summary: string
  type: string
  is_major?: boolean
  emotional_tone?: string
  participants?: string[]
  location?: string
  importance?: string
}

const TYPE_PALETTE = ["#8a5a32", "#b45309", "#10b981", "#c2410c", "#64748b", "#0f766e", "#a16207", "#9f1239", "#78716c"]
const IMP_SIZE: Record<string, number> = { high: 11, medium: 8, low: 6 }
const LANE_H = 34
const AXIS_H = 26
const LABEL_W = 92
const RIGHT_PAD = 44

export default function PlotSwimlane({ events, swimlanes, span, hiddenTypes = [], onOpenEvent }: {
  events: SwimEvent[]
  swimlanes: Record<string, string[]>
  span: { first_chapter: number; last_chapter: number; name: string } | null
  hiddenTypes?: string[]
  onOpenEvent: (ev: SwimEvent) => void
}) {
  const [search, setSearch] = useState("")
  const [selectedChars, setSelectedChars] = useState<string[] | null>(null)
  const [typeFilter, setTypeFilter] = useState<string | null>(null)
  const [impFilter, setImpFilter] = useState<"all" | "mid" | "high">("all")
  const [showDerived, setShowDerived] = useState(false)
  const [zoomK, setZoomK] = useState(1)
  const [zoomTx, setZoomTx] = useState(0)
  const [boxW, setBoxW] = useState(0)
  const boxRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ x: number; tx: number } | null>(null)

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    const obs = new ResizeObserver(([e]) => setBoxW(e.contentRect.width))
    obs.observe(el)
    return () => obs.disconnect()
  }, [])

  const hiddenSet = useMemo(() => new Set(hiddenTypes), [hiddenTypes])
  const derivedCount = useMemo(
    () => events.filter((e) => hiddenSet.has(e.type)).length,
    [events, hiddenSet],
  )
  const visibleBaseEvents = useMemo(
    () => (showDerived || derivedCount === events.length ? events : events.filter((e) => !hiddenSet.has(e.type))),
    [events, hiddenSet, showDerived, derivedCount],
  )

  // 角色 → 事件（swimlanes 是后端给出的事件 ID 映射）
  const charEvents = useMemo(() => {
    const byId = new Map(visibleBaseEvents.map((e) => [e.id, e]))
    const m = new Map<string, SwimEvent[]>()
    for (const [char, ids] of Object.entries(swimlanes)) {
      m.set(char, ids.map((id) => byId.get(id)).filter((e): e is SwimEvent => !!e))
    }
    return m
  }, [visibleBaseEvents, swimlanes])

  const charList = useMemo(() => {
    const q = search.trim().toLowerCase()
    return [...charEvents.entries()]
      .map(([name, evs]) => ({ name, count: evs.length }))
      .sort((a, b) => b.count - a.count)
      .filter((c) => !q || c.name.toLowerCase().includes(q))
  }, [charEvents, search])

  // 默认选前 8 个（事件最多的人物）
  const chars = useMemo(
    () => selectedChars ?? charList.slice(0, 8).map((c) => c.name),
    [selectedChars, charList],
  )
  const toggleChar = (name: string) => {
    setSelectedChars((prev) => {
      const base = prev ?? charList.slice(0, 8).map((c) => c.name)
      return base.includes(name) ? base.filter((n) => n !== name) : [...base, name]
    })
  }

  // 类型调色板（按可见事件实际出现的类型动态分配，稳定排序保证颜色稳定）
  const typeColor = useMemo(() => {
    const types = [...new Set(visibleBaseEvents.map((e) => e.type))].sort()
    const m = new Map<string, string>()
    types.forEach((t, i) => m.set(t, TYPE_PALETTE[i % TYPE_PALETTE.length]))
    return m
  }, [visibleBaseEvents])

  const filtered = useMemo(() => {
    const passImp = (imp?: string) =>
      impFilter === "all" ? true : impFilter === "high" ? imp === "high" : imp !== "low"
    const m = new Map<string, SwimEvent[]>()
    for (const [char, evs] of charEvents) {
      if (!chars.includes(char)) continue
      m.set(char, evs.filter((e) => (!typeFilter || e.type === typeFilter) && passImp(e.importance)))
    }
    return m
  }, [charEvents, chars, typeFilter, impFilter])

  const { minCh, maxCh } = useMemo(() => {
    let min = Infinity, max = -Infinity
    for (const e of events) { min = Math.min(min, e.chapter); max = Math.max(max, e.chapter) }
    return { minCh: min === Infinity ? 1 : min, maxCh: max === -Infinity ? 1 : max }
  }, [events])
  const range = maxCh - minCh || 1
  const contentW = Math.max(0, boxW - LABEL_W - RIGHT_PAD)
  const baseX = useCallback(
    (ch: number) => LABEL_W + ((ch - minCh) / range) * contentW,
    [minCh, range, contentW],
  )
  const zoomedX = useCallback(
    (ch: number) => (baseX(ch) - LABEL_W) * zoomK + zoomTx + LABEL_W,
    [baseX, zoomK, zoomTx],
  )

  const svgH = AXIS_H + chars.length * LANE_H + 8
  const clampedTx = (tx: number, k: number) => {
    const minTx = Math.min(0, boxW - LABEL_W - (contentW * k + LABEL_W))
    const maxTx = 0
    return Math.max(minTx, Math.min(maxTx, tx))
  }
  const zoomBy = (factor: number) => {
    setZoomK((k) => {
      const nk = Math.max(0.5, Math.min(8, k * factor))
      setZoomTx((tx) => clampedTx(tx, nk))
      return nk
    })
  }

  if (events.length === 0) {
    return <div className="flex h-full items-center justify-center text-sm text-stone-400">暂无时间线数据，请先完成章节分析</div>
  }

  return (
    <div className="flex h-full flex-col">
      {/* 筛选工具栏 */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-[var(--c-border)] px-4 py-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-stone-400">类型</span>
        <button
          onClick={() => setTypeFilter(null)}
          className={cn("rounded-full border px-2.5 py-0.5 text-[11px] transition",
            typeFilter === null ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]")}
        >全部</button>
        {[...typeColor.keys()].map((t) => (
          <button
            key={t}
            onClick={() => setTypeFilter(typeFilter === t ? null : t)}
            className={cn("flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] transition",
              typeFilter === t ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]")}
          >
            <span className="size-2 rounded-full" style={{ background: typeColor.get(t) }} />
            {t}
          </button>
        ))}
        <span className="h-4 w-px bg-[var(--c-border)]" />
        <span className="text-[11px] font-semibold uppercase tracking-wider text-stone-400">重要度</span>
        {([["all", "全部"], ["mid", "中+"], ["high", "仅高"]] as const).map(([v, label]) => (
          <button
            key={v}
            onClick={() => setImpFilter(v)}
            className={cn("rounded-full border px-2.5 py-0.5 text-[11px] transition",
              impFilter === v ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-emerald-700 font-medium" : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]")}
          >{label}</button>
        ))}
        {derivedCount > 0 && derivedCount < events.length && (
          <>
            <span className="h-4 w-px bg-[var(--c-border)]" />
            <button
              type="button"
              onClick={() => {
                setShowDerived((v) => !v)
                setTypeFilter(null)
              }}
              aria-pressed={showDerived}
              className={cn(
                "rounded-full border px-2.5 py-0.5 text-[11px] transition",
                showDerived
                  ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-medium text-[var(--c-brand-hover)]"
                  : "border-[var(--c-border)] text-stone-500 hover:border-[var(--c-text-faint)]",
              )}
            >
              登场与物品 (+{derivedCount})
            </button>
          </>
        )}
        <span className="ml-auto text-[11px] text-stone-400 tabular-nums">
          {visibleBaseEvents.length} 事件 · {chars.length} / {charList.length} 条泳道{span ? ` · 伏笔：${span.name}` : ""}
        </span>
      </div>

      <div className="flex min-h-0 flex-1">
        {/* 人物选择面板 */}
        <div className="flex w-[210px] shrink-0 flex-col overflow-hidden border-r border-[var(--c-border)]">
          <div className="border-b border-[var(--c-border)] p-2">
            <label className="flex items-center gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-bg)] px-2 py-1.5">
              <Search size={12} className="shrink-0 text-stone-400" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索角色…"
                aria-label="搜索角色"
                className="w-full bg-transparent text-xs outline-none placeholder:text-stone-400"
              />
            </label>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto py-1">
            {charList.map((c) => {
              const on = chars.includes(c.name)
              return (
                <label key={c.name} className={cn("flex cursor-pointer items-center gap-2 px-2.5 py-1.5 text-xs hover:bg-[var(--c-surface-soft)]", on && "bg-[var(--c-brand-faint)]/60")}>
                  <input type="checkbox" checked={on} onChange={() => toggleChar(c.name)} className="h-3.5 w-3.5 accent-emerald-600" />
                  <span className="size-2 shrink-0 rounded-full" style={{ background: typeColor.get(c.name.slice(0, 1)) ?? "#6b7280", opacity: 0.8 }} />
                  <span className={cn("flex-1 truncate", on ? "font-medium text-stone-800" : "text-stone-500")}>{c.name}</span>
                  <span className="text-[11px] tabular-nums text-stone-400">{c.count}</span>
                </label>
              )
            })}
          </div>
          <div className="border-t border-[var(--c-border)] px-2.5 py-1.5 text-[11px] text-stone-400">
            已选 {chars.length} / 共 {charList.length}
            <div className="mt-1 flex gap-2">
              <button className="text-emerald-700 hover:underline" onClick={() => setSelectedChars(charList.slice(0, 10).map((c) => c.name))}>选前10</button>
              <button className="text-emerald-700 hover:underline" onClick={() => setSelectedChars([])}>清空</button>
            </div>
          </div>
        </div>

        {/* 泳道图 */}
        <div className="flex min-w-0 flex-1 flex-col" ref={boxRef}>
          <div className="flex items-center gap-1 border-b border-[var(--c-border)] px-3 py-1">
            <button onClick={() => zoomBy(1.25)} className="rounded border border-[var(--c-border)] px-2 py-0.5 text-xs hover:bg-[var(--c-surface-soft)]" title="放大">＋</button>
            <button onClick={() => zoomBy(0.8)} className="rounded border border-[var(--c-border)] px-2 py-0.5 text-xs hover:bg-[var(--c-surface-soft)]" title="缩小">－</button>
            <button onClick={() => { setZoomK(1); setZoomTx(0) }} className="rounded border border-[var(--c-border)] px-2 py-0.5 text-xs hover:bg-[var(--c-surface-soft)]" title="重置">1:1</button>
            <span className="ml-1 text-[11px] text-stone-400">{Math.round(zoomK * 100)}%</span>
            <span className="ml-auto text-[11px] text-stone-400">左侧颜色=角色 · 节点颜色=事件类型 · 大小=重要度 · 滚轮缩放</span>
          </div>
          <div
            className="min-h-0 flex-1 overflow-auto"
            onWheel={(e) => { if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return; e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.12 : 0.89) }}
          >
            <svg
              width="100%"
              height={svgH}
              className={cn("block select-none", dragRef.current ? "cursor-grabbing" : "cursor-grab")}
              onPointerDown={(e) => {
                dragRef.current = { x: e.clientX, tx: zoomTx }
                ;(e.target as Element).setPointerCapture?.(e.pointerId)
              }}
              onPointerMove={(e) => {
                if (!dragRef.current) return
                setZoomTx(clampedTx(dragRef.current.tx + (e.clientX - dragRef.current.x), zoomK))
              }}
              onPointerUp={() => { dragRef.current = null }}
              onPointerLeave={() => { dragRef.current = null }}
            >
              <rect width="100%" height={svgH} fill="transparent" />
              {/* 伏笔跨度罩层 */}
              {span && (() => {
                const x1 = zoomedX(span.first_chapter)
                const x2 = zoomedX(span.last_chapter)
                return (
                  <g className="pointer-events-none">
                    <rect x={x1} y={0} width={Math.max(0, x2 - x1)} height={svgH} fill="rgba(180,83,9,0.06)" />
                    <line x1={x1} y1={0} x2={x1} y2={svgH} stroke="rgba(180,83,9,0.5)" strokeWidth={1.5} strokeDasharray="4 3" />
                    <line x1={x2} y1={0} x2={x2} y2={svgH} stroke="rgba(180,83,9,0.5)" strokeWidth={1.5} strokeDasharray="4 3" />
                    <text x={x1 + 6} y={14} fontSize="10" fill="#b45309">{span.name} · 第{span.first_chapter}–{span.last_chapter}章</text>
                  </g>
                )
              })()}
              {/* 章节刻度 */}
              {Array.from({ length: maxCh - minCh + 1 }, (_, i) => minCh + i).map((ch) => (
                <g key={ch}>
                  <line x1={zoomedX(ch)} y1={AXIS_H - 4} x2={zoomedX(ch)} y2={AXIS_H} stroke="#a89e86" strokeWidth={0.5} />
                  <text x={zoomedX(ch)} y={AXIS_H - 8} textAnchor="middle" fontSize={9} fill="#a89e86">{ch}</text>
                  <line x1={zoomedX(ch)} y1={AXIS_H} x2={zoomedX(ch)} y2={svgH} stroke="#e6dfcf" strokeWidth={0.5} opacity={0.4} />
                </g>
              ))}
              {/* 泳道与事件 */}
              {chars.map((char, i) => {
                const y = AXIS_H + i * LANE_H
                const evs = filtered.get(char) ?? []
                return (
                  <g key={char}>
                    {i % 2 === 0 && (
                      <rect x={0} y={y} width="100%" height={LANE_H} fill="#6b6557" opacity={0.03} />
                    )}
                    <text x={8} y={y + LANE_H / 2 + 4} fontSize={12} fontWeight={550} fill="#524d3f">{char}</text>
                    {evs.map((e) => {
                      const imp = e.importance ?? (e.is_major ? "high" : "low")
                      const r = (IMP_SIZE[imp] ?? 6) / 2
                      const cx = zoomedX(e.chapter)
                      const cy = y + LANE_H / 2
                      const color = typeColor.get(e.type) ?? "#a8a29e"
                      return (
                        <g key={e.id} className="cursor-pointer" onClick={() => onOpenEvent(e)}>
                          {imp === "high" && <circle cx={cx} cy={cy} r={r + 3} fill="none" stroke={color} strokeWidth={1} opacity={0.4} />}
                          <circle cx={cx} cy={cy} r={r} fill={color} stroke="#fdfcf7" strokeWidth={1}>
                            <title>{`第${e.chapter}章 · ${e.type}${e.emotional_tone ? ` · ${e.emotional_tone}` : ""}\n${e.summary}`}</title>
                          </circle>
                        </g>
                      )
                    })}
                  </g>
                )
              })}
              {chars.length === 0 && (
                <text x={boxW / 2} y={svgH / 2} textAnchor="middle" fontSize={12} fill="#a89e86">在左侧勾选要查看的角色</text>
              )}
            </svg>
          </div>
        </div>
      </div>
    </div>
  )
}
