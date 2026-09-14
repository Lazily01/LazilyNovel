import { useState } from "react"
import { useParams } from "react-router-dom"
import { BookOpen, Gauge, Loader2, MessageSquare, RefreshCw, ScanEye, User, Waves } from "lucide-react"
import { toast } from "sonner"
import { errorMessage } from "../../lib/errors"
import { extractStyle, type StyleProfile } from "../api/client"

/** 文风页：采样前中后章节，提取7维文风画像（语调/节奏/视角/对话/描写/句式/避讳）。 */
export default function StylePage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [style, setStyle] = useState<StyleProfile | null>(null)
  const [extracting, setExtracting] = useState(false)

  const onExtract = async () => {
    if (!novelId) return
    setExtracting(true)
    try {
      const res = await extractStyle(novelId)
      setStyle(res.style)
      toast.success("文风分析完成")
    } catch (e) {
      toast.error(errorMessage(e, "文风分析失败"))
    } finally {
      setExtracting(false)
    }
  }

  const items: { key: keyof StyleProfile; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { key: "tone", label: "整体语调", icon: Waves },
    { key: "pacing", label: "叙事节奏", icon: Gauge },
    { key: "pov", label: "视角", icon: ScanEye },
    { key: "dialogue_style", label: "对话风格", icon: MessageSquare },
    { key: "description_density", label: "描写密度", icon: BookOpen },
    { key: "sentence_rhythm", label: "句式节奏", icon: Waves },
  ]

  if (!style) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-4xl px-6 py-6 sm:px-8">
          <div className="border-b border-stone-200 pb-5">
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-600">创作档案 · 文风</div>
            <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-stone-900">文风指纹</h1>
            <p className="mt-1.5 max-w-xl text-[13px] leading-relaxed text-stone-500">把语调、节奏、视角和写法禁区整理成可复用的创作依据。</p>
          </div>
          <div className="mt-6 grid border border-stone-300 bg-[#fbf8f0] sm:grid-cols-[1fr_240px]">
            <div className="p-6 sm:p-8">
              <BookOpen className="h-7 w-7 text-stone-500" />
              <h2 className="font-display mt-5 text-xl font-bold text-stone-900">还没有建立文风指纹</h2>
              <p className="mt-2 max-w-lg text-sm leading-7 text-stone-500">系统会采样开篇、中段和后段章节，归纳 6 项写作特征，并列出仿写时需要避开的表达习惯。</p>
            </div>
            <div className="border-t border-stone-300 bg-white/50 p-6 sm:border-l sm:border-t-0">
              <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-stone-400">将生成</div>
              <ul className="mt-3 space-y-2 text-xs text-stone-600">
                <li>语调与叙事视角</li>
                <li>句式与推进节奏</li>
                <li>对话和描写密度</li>
                <li>作者回避的写法</li>
              </ul>
              <button
                onClick={onExtract}
                disabled={extracting}
                className="mt-5 inline-flex w-full items-center justify-center gap-2 bg-emerald-700 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-emerald-800 disabled:opacity-60"
              >
                {extracting ? <Loader2 className="h-4 w-4 animate-spin" /> : <ScanEye className="h-4 w-4" />}
                {extracting ? "正在分析…" : "建立文风指纹"}
              </button>
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-4xl px-6 py-6 sm:px-8">
      <div className="mb-6 flex items-end justify-between gap-4 border-b border-stone-200 pb-5">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-600">创作档案 · 文风</div>
          <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-stone-900">文风指纹</h1>
          <p className="mt-1.5 text-[13px] text-stone-500">写作时可直接对照的风格依据，不是抽象评分。</p>
        </div>
        <button
          onClick={onExtract}
          disabled={extracting}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 px-2.5 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
        >
          {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
          重新分析
        </button>
      </div>

      <div className="grid border-l border-t border-stone-200 sm:grid-cols-2">
        {items.map(({ key, label, icon: Icon }) => {
          const value = style[key]
          if (!value) return null
          return (
            <article key={key} className="border-b border-r border-stone-200 bg-[#fffdf8] p-5">
              <div className="mb-1.5 flex items-center gap-2 text-xs font-medium text-stone-500">
                <Icon className="h-3.5 w-3.5" />
                {label}
              </div>
              <div className="text-sm leading-relaxed text-stone-800">{String(value)}</div>
            </article>
          )
        })}

        {style.taboos && style.taboos.length > 0 && (
          <div className="border-b border-r border-amber-200 bg-amber-50/70 p-5 sm:col-span-2">
            <div className="mb-1.5 flex items-center gap-2 text-xs font-medium text-amber-700">
              <User className="h-3.5 w-3.5" />
              作者回避的写法（仿写时避开）
            </div>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-amber-900">
              {style.taboos.map((t, i) => <li key={i}>{t}</li>)}
            </ul>
          </div>
        )}
      </div>
      </div>
    </div>
  )
}
