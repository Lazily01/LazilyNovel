import { useEffect, useState } from "react"
import { useParams } from "react-router-dom"
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  GripVertical,
  Loader2,
  ListTree,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
  X,
} from "lucide-react"
import { toast } from "sonner"
import {
  beatCheck,
  extractL2,
  fetchL1,
  fetchL2,
  fetchL3,
  generateL3,
  putL1,
  putL2,
  putL3,
  type Beat,
  type L1Outline,
  type OutlineNode,
} from "../api/client"

/**
 * 四层大纲页：
 * - L1 全书总纲（主题/目标/恐惧/结局/红线/冲突）——固定底层约束，可编辑
 * - L2 分卷大纲（事件名称+一句话说明）——可编辑，可从事实层提取
 * - L3 单章节拍（6项）——由 L2 拆解生成，可编辑，可做漂移校验
 * - L4 正文不在此页；正文修改绝不自动改写大纲
 */
export default function OutlinePage() {
  const { novelId } = useParams<{ novelId: string }>()

  // 全局状态：L3 生成后强制刷新 + 展开 L3 卡
  const [l3RefreshKey, setL3RefreshKey] = useState(0)
  const [l3ForcedOpen, setL3ForcedOpen] = useState(false)
  const [generatingL3, setGeneratingL3] = useState(false)

  const onGenerateL3 = async () => {
    if (!novelId) return
    setGeneratingL3(true)
    try {
      const res = await generateL3(novelId)
      toast.success(`拆解完成：${res.beats.length} 章节拍`)
      setL3RefreshKey((k) => k + 1)
      setL3ForcedOpen(true)
    } catch {
      toast.error("拆解失败：请先保存 L2 分卷大纲")
    } finally {
      setGeneratingL3(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl px-6 py-6">
      <div className="mb-5 flex items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          <h2 className="font-display text-base font-bold text-stone-900">四层大纲</h2>
          <p className="text-xs text-stone-400">L1 定死方向 · L2 卷级骨架 · L3 章级节拍 · 正文写作不回头改大纲</p>
        </div>
        <button
          onClick={onGenerateL3}
          disabled={generatingL3}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
        >
          {generatingL3 ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
          {generatingL3 ? "拆解中…" : "拆解单章节拍"}
        </button>
      </div>
      <div className="space-y-6">
        <L1Section novelId={novelId!} />
        <L2Section novelId={novelId!} />
        <L3Section novelId={novelId!} refreshKey={l3RefreshKey} forcedOpen={l3ForcedOpen} />
      </div>
    </div>
  )
}

// ─── L1 总纲 ───────────────────────────────────────────────────────────────
const EMPTY_L1: L1Outline = { theme: "", goal: "", fear: "", ending: "", redlines: [], conflict: "" }

function L1Section({ novelId }: { novelId: string }) {
  const [l1, setL1] = useState<L1Outline>(EMPTY_L1)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [expanded, setExpanded] = useState(true)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    fetchL1(novelId)
      .then((res) => {
        if (!cancelled) setL1({ ...EMPTY_L1, ...res.outline })
      })
      .catch(() => {
        // 之前没有 catch：失败时 finally 关掉 loading，界面显示「空大纲」，
        // 用户会以为这部作品根本没有内容。切作品时也可能被旧响应覆盖。
        if (!cancelled) toast.error("L1 主线大纲加载失败")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId])

  const onSave = async () => {
    setSaving(true)
    try {
      await putL1(novelId, l1)
      toast.success("L1 总纲已保存")
    } catch {
      toast.error("保存失败")
    } finally {
      setSaving(false)
    }
  }

  const field = (label: string, key: keyof L1Outline) => (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-stone-500">{label}</span>
      <input
        value={l1[key] as string}
        onChange={(e) => setL1({ ...l1, [key]: e.target.value })}
        className="w-full rounded-md border border-stone-200 bg-white px-2.5 py-1.5 text-sm focus:border-emerald-400 focus:outline-none focus:ring-1 focus:ring-emerald-200"
      />
    </label>
  )

  if (loading) {
    return <div className="flex h-20 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  return (
    <section className="rounded-lg border border-stone-200 bg-white">
      <button onClick={() => setExpanded(!expanded)} className="flex w-full items-center gap-2 px-4 py-3 text-left">
        {expanded ? <ChevronDown className="h-4 w-4 text-stone-400" /> : <ChevronRight className="h-4 w-4 text-stone-400" />}
        <span className="text-sm font-semibold text-stone-900">L1 · 全书总纲</span>
        <span className="text-xs text-stone-400">全书唯一，定死底层约束</span>
      </button>
      {expanded && (
        <div className="border-t border-stone-100 px-4 py-4">
          <div className="grid gap-3 sm:grid-cols-2">
            {field("核心主题：故事最终要讲清楚什么", "theme")}
            {field("主角终极目标", "goal")}
            {field("最深恐惧", "fear")}
            {field("结局方向（开放式/复仇/登顶）", "ending")}
            <div className="sm:col-span-2">
              {field("核心冲突（主角对抗的势力/宿命）", "conflict")}
            </div>
          </div>
          <div className="mt-3">
            <span className="mb-1 block text-xs font-medium text-stone-500">硬性世界观红线（修炼规则/世界禁忌，一条一行）</span>
            <textarea
              value={l1.redlines.join("\n")}
              onChange={(e) => setL1({ ...l1, redlines: e.target.value.split("\n") })}
              rows={3}
              placeholder={"异火不能直接凭空复活死人\n斗者打不过斗师（正常状态）"}
              className="w-full rounded-md border border-stone-200 bg-white px-2.5 py-1.5 text-sm focus:border-emerald-400 focus:outline-none focus:ring-1 focus:ring-emerald-200"
            />
          </div>
          <div className="mt-3 flex justify-end">
            <button
              onClick={onSave}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
            >
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              保存总纲
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// ─── L2 分卷大纲 ───────────────────────────────────────────────────────────
function L2Section({ novelId }: { novelId: string }) {
  const [outline, setOutline] = useState<OutlineNode[]>([])
  const [loading, setLoading] = useState(true)
  const [extracting, setExtracting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [expanded, setExpanded] = useState(true)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    fetchL2(novelId)
      .then((res) => {
        if (!cancelled) setOutline(res.outline)
      })
      .catch(() => {
        if (!cancelled) toast.error("L2 分卷大纲加载失败")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId])

  const onExtract = async () => {
    setExtracting(true)
    try {
      const res = await extractL2(novelId)
      setOutline(res.outline)
      toast.success("L2 分卷大纲提取完成")
    } catch {
      toast.error("提取失败：请先同步记忆")
    } finally {
      setExtracting(false)
    }
  }

  const onSave = async () => {
    setSaving(true)
    try {
      await putL2(novelId, outline)
      toast.success("L2 分卷大纲已保存")
    } catch {
      toast.error("保存失败")
    } finally {
      setSaving(false)
    }
  }

  const updateVol = (vi: number, patch: Partial<OutlineNode>) => {
    setOutline((prev) => prev.map((v, i) => (i === vi ? { ...v, ...patch } : v)))
  }
  const updateChild = (vi: number, ci: number, patch: Partial<OutlineNode>) => {
    setOutline((prev) => prev.map((v, i) => {
      if (i !== vi || !v.children) return v
      return { ...v, children: v.children.map((c, j) => (j === ci ? { ...c, ...patch } : c)) }
    }))
  }
  const addVol = () => setOutline((p) => [...p, { text: "新卷", description: "", children: [] }])
  const delVol = (vi: number) => setOutline((p) => p.filter((_, i) => i !== vi))
  const addChild = (vi: number) => setOutline((p) => p.map((v, i) => (
    i === vi ? { ...v, children: [...(v.children || []), { text: "新事件", description: "" }] } : v
  )))
  const delChild = (vi: number, ci: number) => setOutline((p) => p.map((v, i) => (
    i === vi ? { ...v, children: (v.children || []).filter((_, j) => j !== ci) } : v
  )))

  if (loading) {
    return <div className="flex h-20 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  return (
    <section className="rounded-lg border border-stone-200 bg-white">
      <button onClick={() => setExpanded(!expanded)} className="flex w-full items-center gap-2 px-4 py-3 text-left">
        {expanded ? <ChevronDown className="h-4 w-4 text-stone-400" /> : <ChevronRight className="h-4 w-4 text-stone-400" />}
        <span className="text-sm font-semibold text-stone-900">L2 · 分卷大纲</span>
        <span className="text-xs text-stone-400">卷级事件清单，只写大事件</span>
        <span className="ml-auto flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
          {outline.length === 0 && (
            <button
              onClick={onExtract}
              disabled={extracting}
              className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
            >
              {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ListTree className="h-3.5 w-3.5" />}
              {extracting ? "提取中…" : "从分析提取"}
            </button>
          )}
        </span>
      </button>
      {expanded && (
        <div className="border-t border-stone-100 px-4 py-4">
          {outline.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-400">还没有分卷大纲——点上方「从分析提取」拆书，或手动添加卷</p>
          ) : (
            <div className="space-y-3">
              {outline.map((vol, vi) => (
                <div key={vi} className="rounded-md border border-stone-200">
                  <div className="flex items-center gap-2 border-b border-stone-100 px-3 py-2">
                    <GripVertical className="h-3.5 w-3.5 text-stone-300" />
                    <input
                      value={vol.text}
                      onChange={(e) => updateVol(vi, { text: e.target.value })}
                      className="flex-1 rounded border border-transparent bg-transparent px-1.5 py-0.5 text-sm font-semibold text-stone-900 transition focus:border-emerald-300 focus:outline-none"
                    />
                    <button onClick={() => addChild(vi)} className="text-stone-400 transition hover:text-emerald-600" title="加事件">
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                    <button onClick={() => delVol(vi)} className="text-stone-400 transition hover:text-red-500" title="删卷">
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="space-y-1 px-3 py-2">
                    {(vol.children || []).map((child, ci) => (
                      <div key={ci} className="flex items-start gap-2">
                        <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-stone-300" />
                        <input
                          value={child.text}
                          onChange={(e) => updateChild(vi, ci, { text: e.target.value })}
                          className="w-40 shrink-0 rounded border border-transparent bg-transparent px-1.5 py-0.5 text-sm text-stone-800 transition focus:border-emerald-300 focus:outline-none"
                        />
                        <input
                          value={child.description || ""}
                          onChange={(e) => updateChild(vi, ci, { description: e.target.value })}
                          placeholder="一句话说明…"
                          className="flex-1 rounded border border-transparent bg-transparent px-1.5 py-0.5 text-xs text-stone-500 transition focus:border-emerald-300 focus:outline-none"
                        />
                        <button onClick={() => delChild(vi, ci)} className="mt-0.5 text-stone-300 transition hover:text-red-500">
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
          <div className="mt-4 flex items-center justify-between">
            <button onClick={addVol} className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 px-2.5 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50">
              <Plus className="h-3.5 w-3.5" /> 加一卷
            </button>
            <div className="flex items-center gap-2">
              {outline.length > 0 && (
                <button
                  onClick={onExtract}
                  disabled={extracting}
                  className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 px-2.5 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
                  title="重新从分析结果提取（覆盖当前编辑）"
                >
                  {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                  重新提取
                </button>
              )}
              <button
                onClick={onSave}
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                保存
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

// ─── L3 单章节拍 ───────────────────────────────────────────────────────────
function L3Section({
  novelId,
  refreshKey,
  forcedOpen,
}: {
  novelId: string
  refreshKey: number
  forcedOpen: boolean
}) {
  const [beats, setBeats] = useState<Beat[]>([])
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [saving, setSaving] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [checking, setChecking] = useState<number | null>(null)
  const [verdicts, setVerdicts] = useState<Record<number, { drifted: boolean; reason: string }>>({})

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    fetchL3(novelId)
      .then((res) => {
        if (!cancelled) setBeats(res.beats)
      })
      .catch(() => {
        if (!cancelled) toast.error("L3 章节节拍加载失败")
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId, refreshKey])

  // 全局拆解按钮触发后自动展开
  useEffect(() => {
    if (forcedOpen) setExpanded(true)
  }, [forcedOpen])

  const onGenerate = async () => {
    setGenerating(true)
    try {
      const res = await generateL3(novelId)
      setBeats(res.beats)
      toast.success(`拆解完成：${res.beats.length} 章节拍`)
    } catch {
      toast.error("拆解失败：请先保存 L2 分卷大纲")
    } finally {
      setGenerating(false)
    }
  }

  const onSave = async () => {
    setSaving(true)
    try {
      await putL3(novelId, beats)
      toast.success("L3 节拍已保存")
    } catch {
      toast.error("保存失败")
    } finally {
      setSaving(false)
    }
  }

  const onCheck = async (chapter: number) => {
    setChecking(chapter)
    try {
      const res = await beatCheck(novelId, chapter)
      setVerdicts((v) => ({ ...v, [chapter]: { drifted: res.drifted, reason: res.reason } }))
      if (res.drifted) {
        toast.warning(`第${chapter}章 节拍漂移：${res.reason}`)
      } else {
        toast.success(`第${chapter}章 符合节拍`)
      }
    } catch {
      toast.error("校验失败")
    } finally {
      setChecking(null)
    }
  }

  const update = (i: number, patch: Partial<Beat>) => {
    setBeats((prev) => prev.map((b, j) => (j === i ? { ...b, ...patch } : b)))
  }

  if (loading) {
    return <div className="flex h-20 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  return (
    <section className="rounded-lg border border-stone-200 bg-white">
      <button onClick={() => setExpanded(!expanded)} className="flex w-full items-center gap-2 px-4 py-3 text-left">
        {expanded ? <ChevronDown className="h-4 w-4 text-stone-400" /> : <ChevronRight className="h-4 w-4 text-stone-400" />}
        <span className="text-sm font-semibold text-stone-900">L3 · 单章节拍</span>
        <span className="text-xs text-stone-400">一章一条，指导写作的最小单元</span>
        <span className="ml-auto" onClick={(e) => e.stopPropagation()}>
          {beats.length === 0 && (
            <button
              onClick={onGenerate}
              disabled={generating}
              className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
            >
              {generating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
              {generating ? "拆解中…（约1-2分钟）" : "从 L2 拆解"}
            </button>
          )}
        </span>
      </button>
      {expanded && (
        <div className="border-t border-stone-100 px-4 py-4">
          {beats.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-400">还没有节拍——点上方「从 L2 拆解」生成单章节拍</p>
          ) : (
            <div className="space-y-2.5">
              {beats.map((b, i) => {
                const verdict = verdicts[b.chapter]
                return (
                  <div key={i} className="rounded-md border border-stone-200 p-3">
                    <div className="flex items-center gap-2">
                      <span className="flex h-6 w-9 shrink-0 items-center justify-center rounded bg-stone-100 text-[11px] font-semibold text-stone-600">
                        {b.chapter}章
                      </span>
                      <input
                        value={b.title}
                        onChange={(e) => update(i, { title: e.target.value })}
                        className="flex-1 rounded border border-transparent bg-transparent px-1.5 py-0.5 text-sm font-semibold text-stone-900 transition focus:border-emerald-300 focus:outline-none"
                      />
                      <button
                        onClick={() => onCheck(b.chapter)}
                        disabled={checking === b.chapter}
                        className="inline-flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
                        title="对比本章实际剧情与节拍"
                      >
                        {checking === b.chapter ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
                        校验
                      </button>
                    </div>
                    {verdict && (
                      <div className={`mt-2 flex items-start gap-1.5 rounded px-2 py-1.5 text-xs ${verdict.drifted ? "bg-amber-50 text-amber-800" : "bg-emerald-50 text-emerald-700"}`}>
                        {verdict.drifted ? <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> : <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" />}
                        <span>{verdict.drifted ? `节拍漂移：${verdict.reason}` : "符合节拍"}</span>
                      </div>
                    )}
                    <div className="mt-2 grid gap-2 sm:grid-cols-2">
                      <label className="block">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">叙事目标</span>
                        <input value={b.goal} onChange={(e) => update(i, { goal: e.target.value })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                      <label className="block">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">出场角色（逗号分隔）</span>
                        <input value={b.characters.join("，")} onChange={(e) => update(i, { characters: e.target.value.split(/[，,]/).filter(Boolean) })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                      <label className="block sm:col-span-2">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">主要事件</span>
                        <input value={b.events} onChange={(e) => update(i, { events: e.target.value })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                      <label className="block">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">情绪曲线（压抑→爆发）</span>
                        <input value={b.emotion} onChange={(e) => update(i, { emotion: e.target.value })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                      <label className="block">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">钩子/结尾悬念</span>
                        <input value={b.hook} onChange={(e) => update(i, { hook: e.target.value })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                      <label className="block sm:col-span-2">
                        <span className="mb-0.5 block text-[10px] font-medium text-stone-400">本章要埋的伏笔</span>
                        <input value={b.foreshadow} onChange={(e) => update(i, { foreshadow: e.target.value })}
                          className="w-full rounded border border-stone-200 px-2 py-1 text-xs focus:border-emerald-300 focus:outline-none" />
                      </label>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
          {beats.length > 0 && (
            <div className="mt-4 flex justify-end">
              <button
                onClick={onSave}
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                保存节拍
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
