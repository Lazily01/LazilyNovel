import { useState } from "react"
import { useParams } from "react-router-dom"
import { BookOpen, Gauge, Loader2, MessageSquare, RefreshCw, ScanEye, User, Waves } from "lucide-react"
import { toast } from "sonner"
import { errorMessage } from "../../lib/errors"
import { extractStyle, type StyleProfile } from "../api/client"

const STYLE_ITEMS: { key: keyof StyleProfile; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: "tone", label: "整体语调", icon: Waves },
  { key: "pacing", label: "叙事节奏", icon: Gauge },
  { key: "pov", label: "视角", icon: ScanEye },
  { key: "dialogue_style", label: "对话风格", icon: MessageSquare },
  { key: "description_density", label: "描写密度", icon: BookOpen },
  { key: "sentence_rhythm", label: "句式节奏", icon: Waves },
]

/** 嵌入式文风指纹卡片：供《全书概览》右栏与 /style/:id 复用。 */
export function StyleFingerprintPanel({ embedded = false }: { embedded?: boolean }) {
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

  if (embedded) {
    return (
      <div className="wb-card overflow-hidden">
        <div className="wb-head">
          <span className="wb-pill">文风</span>
          <h3 className="wb-title">文风指纹</h3>
          <button
            type="button"
            onClick={onExtract}
            disabled={extracting}
            className="ml-auto inline-flex items-center gap-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[11px] text-[var(--c-brand)] transition hover:border-[var(--c-brand)] disabled:opacity-50"
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <ScanEye className="h-3 w-3" />}
            {extracting ? "分析中…" : style ? "重析" : "提取文风"}
          </button>
        </div>
        {style ? (
          <div className="space-y-1.5 px-3.5 py-3 text-xs leading-relaxed text-[var(--c-text-soft)]">
            {STYLE_ITEMS.map(({ key, label }) => {
              const v = style[key]
              if (!v) return null
              return (
                <p key={key}>
                  <b className="font-semibold text-[var(--c-text)]">{label}</b>：{String(v)}
                </p>
              )
            })}
            {style.taboos && style.taboos.length > 0 && (
              <p className="text-[var(--hv2-amber)]">
                <b>避讳</b>：{style.taboos.join("；")}
              </p>
            )}
          </div>
        ) : (
          <div className="px-3.5 py-3 text-xs leading-relaxed text-[var(--c-text-mute)]">
            不再单独占空页；点击右上「提取文风」即可采样章节生成 6 维写法依据。
          </div>
        )}
      </div>
    )
  }

  if (!style) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-4xl px-6 py-6 sm:px-8">
          <div className="border-b border-[var(--c-border)] pb-5">
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--c-brand)]">创作档案 · 文风</div>
            <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-[var(--c-text)]">文风指纹</h1>
            <p className="mt-1.5 max-w-xl text-[13px] leading-relaxed text-[var(--c-text-soft)]">把语调、节奏、视角和写法禁区整理成可复用的创作依据。</p>
          </div>
          <div className="mt-6 grid border border-[var(--c-border)] bg-[var(--c-surface-soft)] sm:grid-cols-[1fr_240px]">
            <div className="p-6 sm:p-8">
              <BookOpen className="h-7 w-7 text-[var(--c-text-soft)]" />
              <h2 className="font-display mt-5 text-xl font-bold text-[var(--c-text)]">还没有建立文风指纹</h2>
              <p className="mt-2 max-w-lg text-sm leading-7 text-[var(--c-text-soft)]">系统会采样开篇、中段和后段章节，归纳 6 项写作特征，并列出仿写时需要避开的表达习惯。</p>
            </div>
            <div className="border-t border-[var(--c-border)] bg-[var(--c-surface)] p-6 sm:border-l sm:border-t-0">
              <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-[var(--c-text-mute)]">将生成</div>
              <ul className="mt-3 space-y-2 text-xs text-[var(--c-text-soft)]">
                <li>语调与叙事视角</li>
                <li>句式与推进节奏</li>
                <li>对话和描写密度</li>
                <li>作者回避的写法</li>
              </ul>
              <button
                onClick={onExtract}
                disabled={extracting}
                className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[var(--c-brand)] px-4 py-2.5 text-sm font-medium text-[var(--c-brand-on)] transition hover:bg-[var(--c-brand-hover)] disabled:opacity-60"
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
        <div className="mb-6 flex items-end justify-between gap-4 border-b border-[var(--c-border)] pb-5">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--c-brand)]">创作档案 · 文风</div>
            <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-[var(--c-text)]">文风指纹</h1>
            <p className="mt-1.5 text-[13px] text-[var(--c-text-soft)]">写作时可直接对照的风格依据，不是抽象评分。</p>
          </div>
          <button
            onClick={onExtract}
            disabled={extracting}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--c-border)] px-2.5 py-1.5 text-xs text-[var(--c-text-soft)] transition hover:bg-[var(--c-surface-soft)] disabled:opacity-50"
          >
            {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            重新分析
          </button>
        </div>

        <div className="grid border-l border-t border-[var(--c-border)] sm:grid-cols-2">
          {STYLE_ITEMS.map(({ key, label, icon: Icon }) => {
            const value = style[key]
            if (!value) return null
            return (
              <article key={key} className="border-b border-r border-[var(--c-border)] bg-[var(--c-surface)] p-5">
                <div className="mb-1.5 flex items-center gap-2 text-xs font-medium text-[var(--c-text-mute)]">
                  <Icon className="h-3.5 w-3.5" />
                  {label}
                </div>
                <div className="text-sm leading-relaxed text-[var(--c-text)]">{String(value)}</div>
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

/** 文风页（保留 /style/:novelId 直达路径） */
export default function StylePage() {
  return <StyleFingerprintPanel />
}
