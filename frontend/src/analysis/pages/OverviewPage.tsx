import { useCallback, useEffect, useState } from "react"
import { useParams } from "react-router-dom"
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  FileCheck2,
  Flame,
  GitBranch,
  HeartPulse,
  LayoutDashboard,
  Loader2,
  RefreshCw,
  Sparkles,
  TrendingUp,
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
import { renderMd } from "../../lib/mdRender"
import {
  WorldDirectory,
  WorldStatusStrip,
  WorldTodos,
  useWorldDeskData,
} from "../components/overview/WorldDirectory"

/**
 * 总概页——一本书的拆解报告（2026-09-13 改版）：
 * 左主栏：章节分析进度条 → 剧情概述 → 故事圣经 → 每卷论述列表
 * 右侧栏：档案目录（跳页）→ 现在要处理 → 结构骨架 → 文风画像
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
  // 规划资产：故事圣经 + 文档（确认表/节拍表/账本）
  const { bible, docs, meta } = usePlanningAssets(novelId)
  // 进度/待办数据（状态条与侧栏档案目录共用）
  const desk = useWorldDeskData(novelId ?? "")
  // 总概 Tab：总概 | 情绪节拍表 | 故事确认表 | 进度账本（文档 tab 无数据不出现）
  const [tab, setTab] = useState<'overview' | 'confirmation' | 'beats' | 'progress'>('overview')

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
      {/* 只有存在附属规划文档时才展示二级切换，避免单独一个“总概”形成重复导航。 */}
      {(docs.beats || docs.confirmation || docs.progress) && <div className="wb-tabs" role="tablist" aria-label="总概视图">
        <button
          role="tab"
          aria-selected={tab === 'overview'}
          className={`wb-tab ${tab === 'overview' ? 'on' : ''}`}
          onClick={() => setTab('overview')}
        >
          <LayoutDashboard size={12} /> 总概
        </button>
        {docs.beats && (
          <button
            role="tab"
            aria-selected={tab === 'beats'}
            className={`wb-tab ${tab === 'beats' ? 'on' : ''}`}
            onClick={() => setTab('beats')}
          >
            <HeartPulse size={12} /> 情绪节拍表
          </button>
        )}
        {docs.confirmation && (
          <button
            role="tab"
            aria-selected={tab === 'confirmation'}
            className={`wb-tab ${tab === 'confirmation' ? 'on' : ''}`}
            onClick={() => setTab('confirmation')}
          >
            <FileCheck2 size={12} /> 故事确认表
          </button>
        )}
        {docs.progress && (
          <button
            role="tab"
            aria-selected={tab === 'progress'}
            className={`wb-tab ${tab === 'progress' ? 'on' : ''}`}
            onClick={() => setTab('progress')}
          >
            <TrendingUp size={12} /> 进度账本
          </button>
        )}
      </div>}

      {tab === 'overview' ? (
      <div className="flex items-start gap-4">
      <div className="min-w-0 flex-1">
      <WorldStatusStrip loading={desk.loading} analyzed={desk.analyzed} total={desk.total} progress={desk.progress} />
      {/* 顶部：全书剧情概述（拆解报告生成后才有，圣经卡同款皮） */}
      {generated && overview && (overview.summary || "").trim() ? (
      <section className="wb-card mb-4">
        <div className="wb-head">
          <span className="wb-pill">概述</span>
          <h2 className="wb-title">剧情概述</h2>
          <button
            onClick={onExtract}
            disabled={extracting}
            className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] disabled:opacity-50"
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            重新生成
          </button>
        </div>
        <div className="wb-premise" style={{ paddingTop: 14, paddingBottom: 16 }}>
          <p>{overview.summary}</p>
        </div>
      </section>
      ) : (
      /* 拆解报告未生成：一条轻提示（不占C位） */
      <section className="mb-5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <BookOpen className="h-3.5 w-3.5 shrink-0 text-[var(--c-text-mute)]" />
          <p className="flex-1 text-xs text-[var(--c-text-soft)]">
            拆解报告（剧情论述/技法/文风画像）尚未生成——写几章并同步后点击生成
          </p>
          <button
            onClick={onExtract}
            disabled={extracting}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
            {extracting ? '生成中…' : '生成拆解报告'}
          </button>
        </div>
      </section>
      )}

      {/* 故事圣经（创作规划：开篇/基调/金手指/冲突/主线）；文档另开页（节拍与确认） */}
      {(bible || meta) && (
        <PlanningSection
            title="故事圣经"
            source={bible?.golden_finger || bible?.core_conflict ? "创作规划 · 一句话建书时设定" : "导入书 · 设定与结构来自图谱与拆解"}
            badge={bible?.word_count ? <>约 {bible.word_count} <small>字/章</small></> : undefined}
          >
            {meta?.description && (
              <div className="wb-premise">
                <div className="wb-plabel">开篇概要</div>
                <p>{meta.description}</p>
              </div>
            )}
            {(meta?.tone || meta?.genre || meta?.audience || bible?.golden_finger) && (
              <div className="wb-fields">
                {(meta?.tone || meta?.genre || meta?.audience) && (
                  <div className="wb-field">
                    <span className="wb-flabel">基调</span>
                    <p>
                      {meta.tone && <><b>文风</b>：{meta.tone}<br /></>}
                      {meta.genre && <><b>题材</b>：{meta.genre}<br /></>}
                      {meta.audience && <><b>读者</b>：{meta.audience}</>}
                    </p>
                  </div>
                )}
                {bible?.golden_finger && (
                  <div className="wb-field">
                    <span className="wb-flabel">金手指</span>
                    <p>{bible.golden_finger}</p>
                  </div>
                )}
              </div>
            )}
            {bible?.core_conflict && (
              <div className="wb-conflict">
                <span className="wb-flabel">核心冲突</span>
                <p>{bible.core_conflict}</p>
              </div>
            )}
            {bible?.mainline && (bible.mainline.opening || bible.mainline.midpoint || bible.mainline.ending) && (
              <div className="wb-mainline">
                <span className="wb-flabel">主线三段式</span>
                <ol>
                  {bible.mainline.opening && (
                    <li><span className="wb-mi">1</span><span><b>开局</b>：{bible.mainline.opening}</span></li>
                  )}
                  {bible.mainline.midpoint && (
                    <li><span className="wb-mi">2</span><span><b>中期</b>：{bible.mainline.midpoint}</span></li>
                  )}
                  {bible.mainline.ending && (
                    <li><span className="wb-mi">3</span><span><b>结局</b>：{bible.mainline.ending}</span></li>
                  )}
                </ol>
              </div>
            )}
          </PlanningSection>
      )}

      {/* 主栏下方：每卷论述列表 */}
      {generated && overview && (overview.volumes?.length ?? 0) > 0 && (
      <div className="mt-4 space-y-2.5">
        {overview.volumes.map((vol, vi) => (
          <VolumeCard
            key={vi}
            vol={vol}
            onOpen={() => { setActiveVol(vol); setModal("vol") }}
          />
        ))}
      </div>
      )}
      </div>

      {/* 右侧栏：档案目录 → 待办 → 结构骨架 → 文风画像 */}
      <div className="w-[300px] shrink-0 space-y-4">
        <WorldDirectory novelId={novelId ?? ""} plannedPersons={desk.plannedPersons} analyzed={desk.analyzed} total={desk.total} />
        <WorldTodos novelId={novelId ?? ""} plannedPersons={desk.plannedPersons} analyzed={desk.analyzed} total={desk.total} />

        {(overview?.skeleton?.length ?? 0) > 0 && (
        <div className="wb-card overflow-hidden">
          <div className="wb-head">
            <span className="wb-pill">骨架</span>
            <h3 className="wb-title">结构骨架</h3>
            <GitBranch className="ml-auto h-3.5 w-3.5 text-[var(--c-text-mute)]" />
          </div>
          <div className="max-h-[320px] overflow-y-auto px-3.5 py-2.5">
            {(overview?.skeleton || []).map((vol, vi) => {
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
        )}

        {(style.tone || style.pacing || style.sentence_rhythm || style.dialogue_style || normalizeTaboos(style.taboos).length > 0) && (
        <div className="wb-card overflow-hidden">
          <div className="wb-head">
            <span className="wb-pill">文风</span>
            <h3 className="wb-title">文风画像</h3>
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
        )}
      </div>
      </div>
      ) : (
        /* 文档 Tab：对应规划文档全文 */
        <section className="wb-card">
          <div className="wb-head">
            <span className="wb-pill">文档</span>
            <h3 className="wb-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 7, margin: 0 }}>
              {tab === 'beats' ? <HeartPulse size={13} /> : tab === 'confirmation' ? <FileCheck2 size={13} /> : <TrendingUp size={13} />}
              {tab === 'beats' ? '情绪节拍表' : tab === 'confirmation' ? '故事规划确认表' : '创作进度账本'}
            </h3>
            <span className="wb-source">
              {tab === 'beats' ? '完整节拍 · 写作时对照' : tab === 'confirmation' ? '书名 / 平台 / 冲突 / 主角 / 字数' : '每5章更新一次'}
            </span>
          </div>
          <div
            className="pm-md"
            style={{ padding: '14px 24px 18px' }}
            dangerouslySetInnerHTML={{ __html: renderMd(docs[tab] ?? '') }}
          />
        </section>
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
    <div className="wb-card px-4 py-3.5">
      <div className="flex items-center gap-2">
        <span className="font-display text-[13px] font-bold" style={{ color: 'var(--c-text)' }}>{vol.name}</span>
        <span className="text-[10.5px]" style={{ color: 'var(--c-text-mute)' }}>{vol.range}</span>
        <button onClick={onOpen} className="ml-auto text-[11px] text-emerald-600 transition hover:text-emerald-700">
          完整拆解 →
        </button>
      </div>
      <p className="mt-1.5 text-[13px] leading-[1.8]" style={{ color: 'var(--c-text-soft)' }}>{vol.summary}</p>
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
