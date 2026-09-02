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
      <div className="flex flex-col items-center justify-center gap-4 py-20 text-center">
        <BookOpen className="h-10 w-10 text-stone-300" />
        <div>
          <p className="text-sm font-medium text-stone-700">还没有文风画像</p>
          <p className="mt-1 text-xs text-stone-400">采样前中后章节，拆解本书的写作风格（供仿写参考）</p>
        </div>
        <button
          onClick={onExtract}
          disabled={extracting}
          className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
        >
          {extracting ? <Loader2 className="animate-spin" /> : <BookOpen className="h-4 w-4" />}
          {extracting ? "分析中…" : "分析文风"}
        </button>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-3xl px-6 py-6">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="font-display text-base font-bold text-stone-900">文风画像</h2>
        <button
          onClick={onExtract}
          disabled={extracting}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 px-2.5 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
        >
          {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
          重新分析
        </button>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {items.map(({ key, label, icon: Icon }) => {
          const value = style[key]
          if (!value) return null
          return (
            <div key={key} className="rounded-lg border border-stone-200 bg-white p-4">
              <div className="mb-1.5 flex items-center gap-2 text-xs font-medium text-stone-500">
                <Icon className="h-3.5 w-3.5" />
                {label}
              </div>
              <div className="text-sm leading-relaxed text-stone-800">{String(value)}</div>
            </div>
          )
        })}

        {style.taboos && style.taboos.length > 0 && (
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 sm:col-span-2">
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
  )
}
