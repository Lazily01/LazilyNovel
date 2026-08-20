import { useCallback, useEffect, useState } from "react"
import { useParams } from "react-router-dom"
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  Flame,
  GitBranch,
  Loader2,
  RefreshCw,
  Sparkles,
  Waves,
  X,
} from "lucide-react"
import { toast } from "sonner"
import {
  extractOverview,
  fetchOverview,
  type OverviewReport,
  type VolumeOverview,
} from "../api/client"
import { PlanningSection, usePlanningAssets } from "../lib/planningAssets"
import { renderMd } from "../../components/homePage/mdRender"

/**
 * 总概页——一本书的拆解报告：
 * 顶部：全书剧情概述（可读文字）
 * 中间：每卷论述列表（卷名+论述+技法标签，点开弹窗看完整拆解）
 * 右侧上：结构骨架（卷→事件树）
 * 右侧下：文风（论述要点，点开弹窗看完整画像）
 */
export default function OverviewPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [overview, setOverview] = useState<OverviewReport | null>(null)
  const [generated, setGenerated] = useState(false)
  const [loading, setLoading] = useState(true)
  const [extracting, setExtracting] = useState(false)
  const [modal, setModal] = useState<"vol" | "style" | null>(null)
  const [activeVol, setActiveVol] = useState<VolumeOverview | null>(null)
  const [expandedVols, setExpandedVols] = useState<Set<number>>(new Set([0]))
  // 规划资产：核心冲突/主线三段式 + 节拍表/进度账本（建书时设定）
  const { bible, docs, meta } = usePlanningAssets(novelId)
  // 章节进度摘要（已写/总章数）
  const [progress, setProgress] = useState<{ written: number; total: number; latest: string } | null>(null)

  useEffect(() => {
    const storyId = Number(novelId)
    if (!storyId) return
    import('../../lib/api/chapters')
      .then(({ listChapters }) => listChapters(storyId))
      .then((chs) => {
        const written = chs.filter((c) => (c.novel_content || '').trim())
        const latest = written.reduce(
          (a, b) => (a.chapter_number > b.chapter_number ? a : b),
          written[0] ?? null,
        )
        setProgress({
          written: written.length,
          total: chs.length,
          latest: latest ? `第${latest.chapter_number}章《${latest.title ?? ''}》` : '',
        })
      })
      .catch(() => setProgress(null))
  }, [novelId])

  const load = useCallback(async () => {
    if (!novelId) return
    setLoading(true)
    try {
      const res = await fetchOverview(novelId)
      setOverview(res.overview)
      setGenerated(res.generated)
    } catch {
      setOverview(null)
    } finally {
      setLoading(false)
    }
  }, [novelId])

  useEffect(() => {
    void load()
  }, [load])

  const onExtract = async () => {
    if (!novelId) return
    setExtracting(true)
    toast.info("正在生成拆解报告（论述+技法+文风），约2-4分钟…")
    try {
      const res = await extractOverview(novelId)
      setOverview(res.overview)
      setGenerated(true)
      toast.success("拆解报告生成完成")
    } catch {
      toast.error("生成失败：请先同步记忆")
    } finally {
      setExtracting(false)
    }
  }

  if (loading) {
    return <div className="flex h-40 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  const style = overview?.style || {}

  return (
    <div className="px-6 py-5">
      {/* 顶部：全书剧情概述（拆解报告生成后才有） */}
      {generated && overview ? (
      <section className="mb-4 rounded-lg border border-stone-200 bg-white px-5 py-4">        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-[13px] font-semibold text-stone-500">剧情概述</h2>
          <button
            onClick={onExtract}
            disabled={extracting}
            className="inline-flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            重新生成
          </button>
        </div>
        <p className="text-[13.5px] leading-[1.9] text-stone-800">{overview.summary}</p>
      </section>
      ) : (
      /* 拆解报告未生成：紧凑引导（规划资产照常显示在下方） */
      <section className="mb-4 rounded-lg border border-stone-200 bg-white px-5 py-3.5">
        <div className="flex items-center gap-3">
          <BookOpen className="h-4 w-4 shrink-0 text-stone-400" />
          <p className="flex-1 text-xs text-stone-500">
            拆解报告（剧情论述/技法/文风画像）尚未生成——写几章并同步后点击生成
          </p>
          <button
            onClick={onExtract}
            disabled={extracting}
            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
            {extracting ? '生成中…' : '生成拆解报告'}
          </button>
        </div>
      </section>
      )}

      {/* 全书进度摘要（写作状态仪表盘） */}
      {progress && progress.total > 0 && (
        <section className="mb-4 rounded-lg border border-stone-200 bg-white px-5 py-3.5">
          <div className="flex items-center gap-3">
            <span className="text-xs font-semibold text-stone-600">全书进度</span>
            <span className="font-display text-sm font-bold tabular-nums text-stone-900">
              {progress.written}/{progress.total} 章
            </span>
            <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-stone-100">
              <div
                className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500 transition-all duration-500"
                style={{ width: `${progress.total ? Math.round((progress.written / progress.total) * 100) : 0}%` }}
              />
            </div>
            <span className="text-[11px] text-stone-400">
              {progress.total ? Math.round((progress.written / progress.total) * 100) : 0}%
            </span>
            {progress.latest && (
              <span className="shrink-0 text-[11px] text-stone-400">最近更新：{progress.latest}</span>
            )}
          </div>
        </section>
      )}

      {/* 创作规划（故事圣经：开篇/文风/金手指/冲突/主线/节拍/进度） */}
      {(bible || docs.beats || docs.progress || docs.confirmation || meta) && (
        <PlanningSection title="创作规划（一句话建书时设定）">
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {meta?.description && (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">开篇概要</div>
                <p className="mt-1 text-xs leading-relaxed text-stone-700">{meta.description}</p>
              </div>
            )}
            {(meta?.tone || meta?.genre || meta?.audience) && (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">基调</div>
                <div className="mt-1 space-y-0.5 text-xs leading-relaxed text-stone-700">
                  {meta.tone && <p>文风：{meta.tone}</p>}
                  {meta.genre && <p>题材：{meta.genre}</p>}
                  {meta.audience && <p>读者：{meta.audience}</p>}
                </div>
              </div>
            )}
            {bible?.golden_finger && (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">金手指</div>
                <p className="mt-1 text-xs leading-relaxed text-stone-700">{bible.golden_finger}</p>
              </div>
            )}
            {bible?.word_count ? (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">每章字数</div>
                <p className="mt-1 text-xs leading-relaxed text-stone-700">约 {bible.word_count} 字</p>
              </div>
            ) : null}
            {bible?.core_conflict && (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">核心冲突</div>
                <p className="mt-1 text-xs leading-relaxed text-stone-700">{bible.core_conflict}</p>
              </div>
            )}
            {bible?.mainline && (
              <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-2.5">
                <div className="text-[11px] font-semibold text-stone-500">主线三段式</div>
                <div className="mt-1 space-y-0.5 text-xs leading-relaxed text-stone-700">
                  {bible.mainline.opening && <p>开局：{bible.mainline.opening}</p>}
                  {bible.mainline.midpoint && <p>中期：{bible.mainline.midpoint}</p>}
                  {bible.mainline.ending && <p>结局：{bible.mainline.ending}</p>}
                </div>
              </div>
            )}
          </div>
          {docs.confirmation && (
            <details className="mt-2">
              <summary className="cursor-pointer text-[11px] font-semibold text-stone-500 transition hover:text-stone-800">
                故事规划确认表（书名/平台/冲突/主角/字数）
              </summary>
              <div className="pm-md mt-2 max-h-60 overflow-y-auto rounded-md border border-stone-200 bg-[var(--c-surface)] p-3.5"
                dangerouslySetInnerHTML={{ __html: renderMd(docs.confirmation) }}
              />
            </details>
          )}
          {docs.beats && (
            <details className="mt-2">
              <summary className="cursor-pointer text-[11px] font-semibold text-stone-500 transition hover:text-stone-800">
                情绪节拍表（完整）
              </summary>
              <div className="pm-md mt-2 max-h-80 overflow-y-auto rounded-md border border-stone-200 bg-[var(--c-surface)] p-3.5"
                dangerouslySetInnerHTML={{ __html: renderMd(docs.beats) }}
              />
            </details>
          )}
          {docs.progress && (
            <details className="mt-2">
              <summary className="cursor-pointer text-[11px] font-semibold text-stone-500 transition hover:text-stone-800">
                创作进度账本（每5章更新）
              </summary>
              <div className="pm-md mt-2 max-h-80 overflow-y-auto rounded-md border border-stone-200 bg-[var(--c-surface)] p-3.5"
                dangerouslySetInnerHTML={{ __html: renderMd(docs.progress) }}
              />
            </details>
          )}
        </PlanningSection>
      )}

      {/* 左右布局（拆解报告生成后才有） */}
      {generated && overview && (
      <div className="flex items-start gap-4">
        {/* 中间：每卷论述列表 */}
        <div className="min-w-0 flex-1 space-y-2.5">
          {overview.volumes.map((vol, vi) => (
            <VolumeCard
              key={vi}
              vol={vol}
              onOpen={() => { setActiveVol(vol); setModal("vol") }}
            />
          ))}
        </div>

        {/* 右侧栏 */}
        <div className="w-[300px] shrink-0 space-y-4">
          {/* 结构骨架 */}
          <div className="rounded-lg border border-stone-200 bg-white">
            <div className="flex items-center justify-between border-b border-stone-100 px-3.5 py-2.5">
              <span className="text-xs font-semibold text-stone-600">结构骨架</span>
              <GitBranch className="h-3.5 w-3.5 text-stone-400" />
            </div>
            <div className="max-h-[320px] overflow-y-auto px-3.5 py-2.5">
              {(overview.skeleton || []).map((vol, vi) => {
                const isOpen = expandedVols.has(vi)
                return (
                  <div key={vi}>
                    <button
                      onClick={() => setExpandedVols((prev) => {
                        const next = new Set(prev)
                        if (next.has(vi)) next.delete(vi); else next.add(vi)
                        return next
                      })}
                      className="flex w-full items-center gap-1 py-1 text-left text-xs font-semibold text-stone-800 transition hover:text-emerald-700"
                    >
                      {isOpen ? <ChevronDown className="h-3 w-3 text-stone-400" /> : <ChevronRight className="h-3 w-3 text-stone-400" />}
                      {vol.text}
                    </button>
                    {isOpen && (
                      <div className="pb-1 pl-4">
                        {(vol.children || []).map((ev, ci) => (
                          <div key={ci} className="flex items-start gap-1.5 py-0.5 text-[11.5px] text-stone-500">
                            <span className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-stone-300" />
                            {ev.text}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </div>

          {/* 文风 */}
          <div className="rounded-lg border border-stone-200 bg-white">
            <div className="flex items-center justify-between border-b border-stone-100 px-3.5 py-2.5">
              <span className="text-xs font-semibold text-stone-600">文风</span>
              <button onClick={() => setModal("style")} className="text-[11px] text-emerald-600 transition hover:text-emerald-700">
                完整画像 →
              </button>
            </div>
            <div className="space-y-1.5 px-3.5 py-2.5 text-xs leading-relaxed text-stone-600">
              {style.tone && <p><b className="font-semibold text-stone-800">语调</b>：{style.tone}</p>}
              {style.pacing && <p><b className="font-semibold text-stone-800">节奏</b>：{style.pacing}</p>}
              {style.sentence_rhythm && <p><b className="font-semibold text-stone-800">句式</b>：{style.sentence_rhythm}</p>}
              {style.dialogue_style && <p><b className="font-semibold text-stone-800">对话</b>：{style.dialogue_style}</p>}
              {normalizeTaboos(style.taboos).length > 0 && (
                <p><b className="font-semibold text-stone-800">避讳</b>：{normalizeTaboos(style.taboos).join("；")}</p>
              )}
            </div>
          </div>
        </div>
      </div>
      )}

      {/* 弹窗 */}
      {modal === "vol" && activeVol && (
        <VolModal vol={activeVol} onClose={() => setModal(null)} />
      )}
      {modal === "style" && (
        <StyleModal style={style as unknown as Record<string, unknown>} onClose={() => setModal(null)} />
      )}
    </div>
  )
}

// 防御：LLM 返回的 taboos 可能是字符串而非数组
function normalizeTaboos(raw: unknown): string[] {
  if (Array.isArray(raw)) return raw.filter((t): t is string => typeof t === "string")
  if (typeof raw === "string" && raw) return [raw]
  return []
}

// ─── 卷论述卡片 ────────────────────────────────────────────────────────────
function VolumeCard({ vol, onOpen }: { vol: VolumeOverview; onOpen: () => void }) {
  const tech = vol.techniques || {}
  return (
    <div className="rounded-lg border border-stone-200 bg-white px-4 py-3.5">
      <div className="flex items-center gap-2">
        <span className="text-[12.5px] font-bold text-stone-900">{vol.name}</span>
        <span className="text-[10.5px] text-stone-400">{vol.range}</span>
        <button onClick={onOpen} className="ml-auto text-[11px] text-emerald-600 transition hover:text-emerald-700">
          完整拆解 →
        </button>
      </div>
      <p className="mt-1.5 text-[13px] leading-[1.8] text-stone-600">{vol.summary}</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {(tech.爽点 || []).slice(0, 2).map((s, i) => (
          <span key={i} className="inline-flex items-center gap-1 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10.5px] text-amber-700">
            <Flame className="h-2.5 w-2.5" />{s}
          </span>
        ))}
        {tech.情绪 && (
          <span className="inline-flex items-center gap-1 rounded border border-stone-200 bg-stone-50 px-1.5 py-0.5 text-[10.5px] text-stone-500">
            <Waves className="h-2.5 w-2.5" />{tech.情绪}
          </span>
        )}
        {(tech.伏笔 || []).length > 0 && (
          <span className="rounded border border-stone-200 bg-stone-50 px-1.5 py-0.5 text-[10.5px] text-stone-500">
            伏笔 {(tech.伏笔 || []).length} 条
          </span>
        )}
      </div>
    </div>
  )
}

// ─── 弹窗：完整卷拆解 ─────────────────────────────────────────────────────
function ModalShell({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-6" onClick={onClose}>
      <div
        className="max-h-[80vh] w-full max-w-2xl overflow-y-auto rounded-xl border border-stone-200 bg-white p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h3 className="font-display text-[15px] font-bold text-stone-900">{title}</h3>
          <button onClick={onClose} className="text-stone-400 transition hover:text-stone-600">
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}

function VolModal({ vol, onClose }: { vol: VolumeOverview; onClose: () => void }) {
  const tech = vol.techniques || {}
  return (
    <ModalShell title={`${vol.name} · ${vol.range} — 完整拆解`} onClose={onClose}>
      <div className="space-y-4 text-[13px] leading-relaxed">
        <div>
          <div className="mb-1 text-xs font-semibold text-stone-500">论述</div>
          <p className="text-stone-700">{vol.summary}</p>
        </div>
        {tech.爽点 && tech.爽点.length > 0 && (
          <div>
            <div className="mb-1 text-xs font-semibold text-stone-500">技法 · 爽点节奏</div>
            <ul className="list-inside list-disc space-y-1 text-stone-700">
              {tech.爽点.map((s, i) => <li key={i}>{s}</li>)}
            </ul>
          </div>
        )}
        {tech.钩子 && (
          <div>
            <div className="mb-1 text-xs font-semibold text-stone-500">技法 · 章末钩子</div>
            <p className="text-stone-700">{tech.钩子}</p>
          </div>
        )}
        {tech.情绪 && (
          <div>
            <div className="mb-1 text-xs font-semibold text-stone-500">技法 · 情绪曲线</div>
            <p className="text-stone-700">{tech.情绪}</p>
          </div>
        )}
        {tech.伏笔 && tech.伏笔.length > 0 && (
          <div>
            <div className="mb-1 text-xs font-semibold text-stone-500">技法 · 伏笔网络</div>
            <ul className="list-inside list-disc space-y-1 text-stone-700">
              {tech.伏笔.map((f, i) => <li key={i}>{f}</li>)}
            </ul>
          </div>
        )}
      </div>
    </ModalShell>
  )
}

function StyleModal({ style, onClose }: { style: Record<string, unknown>; onClose: () => void }) {
  const items: [string, string][] = [
    ["整体语调", "tone"],
    ["叙事节奏", "pacing"],
    ["视角", "pov"],
    ["对话风格", "dialogue_style"],
    ["描写密度", "description_density"],
    ["句式节奏", "sentence_rhythm"],
  ]
  // 防御：LLM 可能返回字符串而非数组
  const taboos = normalizeTaboos(style.taboos)
  return (
    <ModalShell title="文风画像 — 完整" onClose={onClose}>
      <div className="space-y-3">
        {items.map(([label, key]) => {
          const v = style[key]
          if (!v) return null
          return (
            <div key={key} className="flex gap-3">
              <span className="w-20 shrink-0 text-xs font-semibold text-stone-500">{label}</span>
              <span className="text-[13px] text-stone-700">{String(v)}</span>
            </div>
          )
        })}
        {taboos.length > 0 && (
          <div className="flex gap-3">
            <span className="w-20 shrink-0 text-xs font-semibold text-amber-600">避讳写法</span>
            <span className="text-[13px] text-amber-800">{taboos.join("；")}</span>
          </div>
        )}
      </div>
    </ModalShell>
  )
}
