import { useCallback, useEffect, useState } from "react"
import { useParams } from "react-router-dom"
import { Loader2, ListTree, RefreshCw, ChevronRight } from "lucide-react"
import { toast } from "sonner"
import { extractOutline, fetchOutline, type OutlineNode } from "../api/client"

/** 大纲页：拆书——从已分析事实层提取的剧情大纲树（卷→章要点）。 */
export default function OutlinePage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [outline, setOutline] = useState<OutlineNode[]>([])
  const [generated, setGenerated] = useState(false)
  const [loading, setLoading] = useState(true)
  const [extracting, setExtracting] = useState(false)
  const [expanded, setExpanded] = useState<Set<number>>(new Set())

  const load = useCallback(async () => {
    if (!novelId) return
    setLoading(true)
    try {
      const res = await fetchOutline(novelId)
      setOutline(res.outline)
      setGenerated(res.generated)
    } catch {
      setOutline([])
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
    try {
      const res = await extractOutline(novelId)
      setOutline(res.outline)
      setGenerated(true)
      toast.success("大纲提取完成")
    } catch (e: any) {
      toast.error(e?.message || "大纲提取失败，请先同步记忆")
    } finally {
      setExtracting(false)
    }
  }

  if (loading) {
    return <div className="flex h-40 items-center justify-center text-stone-400"><Loader2 className="animate-spin" /></div>
  }

  if (!generated || outline.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-4 py-20 text-center">
        <ListTree className="h-10 w-10 text-stone-300" />
        <div>
          <p className="text-sm font-medium text-stone-700">还没有剧情大纲</p>
          <p className="mt-1 text-xs text-stone-400">从已分析的事实层提炼卷→章要点树，一眼看清全书结构</p>
        </div>
        <button
          onClick={onExtract}
          disabled={extracting}
          className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-emerald-700 disabled:opacity-60"
        >
          {extracting ? <Loader2 className="animate-spin" /> : <ListTree className="h-4 w-4" />}
          {extracting ? "提取中…（约1-2分钟）" : "提取大纲"}
        </button>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-3xl px-6 py-6">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="font-display text-base font-bold text-stone-900">剧情大纲</h2>
        <button
          onClick={onExtract}
          disabled={extracting}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 px-2.5 py-1.5 text-xs text-stone-500 transition hover:bg-stone-50 disabled:opacity-50"
        >
          {extracting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
          重新提取
        </button>
      </div>

      <div className="space-y-3">
        {outline.map((vol, vi) => {
          const isOpen = !expanded.has(vi)
          return (
            <div key={vi} className="rounded-lg border border-stone-200 bg-white">
              <button
                onClick={() => setExpanded((prev) => {
                  const next = new Set(prev)
                  if (next.has(vi)) next.delete(vi); else next.add(vi)
                  return next
                })}
                className="flex w-full items-center gap-2 px-4 py-3 text-left"
              >
                <ChevronRight className={`h-4 w-4 text-stone-400 transition-transform ${isOpen ? "rotate-90" : ""}`} />
                <span className="text-sm font-semibold text-stone-900">{vol.text}</span>
                {vol.children && (
                  <span className="ml-auto text-xs text-stone-400">{vol.children.length} 个要点</span>
                )}
              </button>
              {isOpen && vol.children && (
                <div className="border-t border-stone-100 px-4 py-3">
                  <ol className="space-y-2">
                    {vol.children.map((ch, ci) => (
                      <li key={ci} className="flex items-start gap-2.5 text-sm text-stone-700">
                        <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded bg-stone-100 text-[10px] font-medium text-stone-500">
                          {ci + 1}
                        </span>
                        {ch.text}
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
