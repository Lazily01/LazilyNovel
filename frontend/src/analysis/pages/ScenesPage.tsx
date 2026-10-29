/**
 * ScenesPage — 剧本场景页（实验室「场景库」）。
 *
 * 按章查看该章的剧本场景列表（场景标题/地点/时间/关键对白/角色/事件类型/情绪基调）。
 * 数据来自 analyzer /scenes 端点：**LLM 精修结果优先 → 规则版回退**，页头会标出
 * 当前章用的是哪一种。
 *
 * 2026-09-15 成本改造：分析主链路不再每章预抽场景。原因——场景不属于「世界观
 * 抽取」：ChapterFact 的十类字段由一次调用全部产出、服务六个工作台 tab；而场景
 * 是**另一次独立的 LLM 调用**，只服务本页与「编辑世界」的地点详情两个展示型
 * 消费者。现默认规则版（免费、即时、字段完全相同），想看更细的场景边界时用户
 * 点「AI 精修」，只为真正在意的那一章付费。
 *
 * 设计语言：warm-editorial——页头 eyebrow + 衬线标题，暖纸卡片。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import { Clapperboard, Loader2, Sparkles } from "lucide-react"
import { toast } from "sonner"
import {
  extractChapterScenesLLM,
  fetchChapterScenes,
  fetchChapters,
  fetchNovel,
} from "@/api/client"
import type { AnalysisChapter, Novel, Scene } from "@/api/types"
import { SceneCard, SCENE_BORDER_COLORS } from "@/components/shared/ScenePanel"

export default function ScenesPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [novel, setNovel] = useState<Novel | null>(null)
  const [chapters, setChapters] = useState<AnalysisChapter[]>([])
  const [currentChapterNum, setCurrentChapterNum] = useState<number | null>(null)
  const [scenes, setScenes] = useState<Scene[]>([])
  const [loading, setLoading] = useState(true)
  const [scenesLoading, setScenesLoading] = useState(false)
  const [sceneError, setSceneError] = useState(false)
  const [activeSceneIndex, setActiveSceneIndex] = useState(0)
  /** 当前章场景的数据来源：llm = 已用 AI 精修过；rule = 规则版分段（免费） */
  const [sceneSource, setSceneSource] = useState<"llm" | "rule" | null>(null)
  const [refining, setRefining] = useState(false)
  const sceneCacheRef = useRef(new Map<number, Scene[]>())
  const sourceCacheRef = useRef(new Map<number, "llm" | "rule">())
  /** 当前选中章号的最新值（供异步回调判断「用户是否已切走」） */
  const currentChapterRef = useRef<number | null>(null)
  const cacheNovelIdRef = useRef<string | null>(null)
  const loadTokenRef = useRef(0)

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    // 切换小说时清空场景缓存与旧状态，避免跨小说污染
    if (cacheNovelIdRef.current !== novelId) {
      cacheNovelIdRef.current = novelId
      sceneCacheRef.current.clear()
      sourceCacheRef.current.clear()
      setScenes([])
      setSceneSource(null)
      setActiveSceneIndex(0)
      setLoading(true)
    }
    Promise.all([
      fetchNovel(novelId).catch(() => null),
      fetchChapters(novelId).catch(() => ({ chapters: [] as AnalysisChapter[] })),
    ]).then(([n, ch]) => {
      if (cancelled) return
      setNovel(n)
      const chs = ch.chapters || []
      setChapters(chs)
      if (chs.length > 0) setCurrentChapterNum(chs[0].chapter_num)
    }).finally(() => {
      if (!cancelled) setLoading(false)
    })
    return () => { cancelled = true }
  }, [novelId])

  const loadScenes = useCallback((chapterNum: number) => {
    if (!novelId) return
    const token = ++loadTokenRef.current
    setScenesLoading(true)
    setSceneError(false)

    const cached = sceneCacheRef.current.get(chapterNum)
    if (cached) {
      setScenes(cached)
      setSceneSource(sourceCacheRef.current.get(chapterNum) ?? null)
      setActiveSceneIndex(0)
      setScenesLoading(false)
      return
    }

    fetchChapterScenes(novelId, chapterNum)
      .then((resp) => {
        if (token !== loadTokenRef.current) return
        const src = resp.source ?? "rule"
        setScenes(resp.scenes)
        setSceneSource(src)
        setActiveSceneIndex(0)
        sceneCacheRef.current.set(chapterNum, resp.scenes)
        sourceCacheRef.current.set(chapterNum, src)
      })
      .catch(() => {
        if (token !== loadTokenRef.current) return
        setSceneError(true)
        setScenes([])
      })
      .finally(() => {
        setScenesLoading(false)
      })
  }, [novelId])

  /**
   * 用 LLM 精修当前章场景 —— **按需触发，会产生一次 LLM 调用的费用**。
   *
   * 2026-09-15 起分析主链路不再每章预抽场景，默认走规则版（免费、即时）。
   * 失败时保留已展示的场景（不清空、不显示整页错误），只用 toast 提示 ——
   * 「精修没成功」和「场景加载失败」是两件不同的事。
   */
  const refineScenes = useCallback(async () => {
    if (!novelId || currentChapterNum == null || refining) return
    const chapterNum = currentChapterNum
    setRefining(true)
    try {
      const resp = await extractChapterScenesLLM(novelId, chapterNum)
      sceneCacheRef.current.set(chapterNum, resp.scenes)
      sourceCacheRef.current.set(chapterNum, "llm")
      // 只有用户仍停留在该章时才回写 UI，避免慢响应覆盖已切换的章节
      if (chapterNum === currentChapterRef.current) {
        setScenes(resp.scenes)
        setSceneSource("llm")
        setActiveSceneIndex(0)
      }
      toast.success(`已精修第 ${chapterNum} 章：${resp.scene_count} 个场景`)
    } catch {
      toast.error("AI 精修失败，请稍后重试（本次未产生变更）")
    } finally {
      setRefining(false)
    }
  }, [novelId, currentChapterNum, refining])

  useEffect(() => {
    currentChapterRef.current = currentChapterNum
  }, [currentChapterNum])

  useEffect(() => {
    if (currentChapterNum == null) return
    loadScenes(currentChapterNum)
  }, [currentChapterNum, loadScenes])

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center text-stone-400">
        加载章节…
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {/* 页头：eyebrow + 衬线标题 + 章节选择 */}
      <div className="flex shrink-0 items-end justify-between gap-3 border-b border-stone-100 px-5 py-3.5">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
            工具 · 场景
          </div>
          <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">剧本场景</h1>
        </div>
        <div className="flex items-center gap-3">
          <select
            className="h-8 rounded-lg border border-stone-200 bg-[var(--c-surface)] px-2.5 text-xs text-stone-700 focus:outline-none focus:ring-2 focus:ring-emerald-200"
            value={currentChapterNum ?? ""}
            onChange={(e) => setCurrentChapterNum(Number(e.target.value))}
          >
            {chapters.map((ch) => (
              <option key={ch.chapter_num} value={ch.chapter_num}>
                {ch.title || `第${ch.chapter_num}章`}
              </option>
            ))}
          </select>
          <span
            className="text-[11px] text-stone-500 tabular-nums"
            title={
              sceneSource === "llm"
                ? "本章场景已用 AI 精修过"
                : "规则版分段（免费、即时）。点右侧「AI 精修」可让它读原文重划场景边界"
            }
          >
            {scenesLoading
              ? "提取中…"
              : `${scenes.length} 个场景${
                  sceneSource ? ` · ${sceneSource === "llm" ? "已精修" : "规则版"}` : ""
                }`}
          </span>
          <button
            onClick={refineScenes}
            disabled={refining || currentChapterNum == null}
            title="用 AI 读原文重划本章的场景边界（会产生一次 LLM 调用）"
            className="flex h-8 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 text-xs text-emerald-700 transition hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {refining ? (
              <Loader2 size={12} className="animate-spin" />
            ) : (
              <Sparkles size={12} />
            )}
            {refining ? "精修中…" : "AI 精修"}
          </button>
        </div>
      </div>

      {/* 场景列表 */}
      <div className="flex-1 overflow-y-auto p-4">
        {sceneError ? (
          <p className="text-sm text-red-500">场景加载失败，请重试</p>
        ) : scenesLoading ? (
          <p className="text-sm text-stone-400">正在提取场景…</p>
        ) : scenes.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-16 text-stone-400">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
              <Clapperboard size={22} strokeWidth={1.5} className="text-stone-300" />
            </div>
            <p className="text-xs text-stone-500">
              {novel && novel.total_chapters > 0
                ? "本章未切分出场景。可点右上「AI 精修」让模型读原文重划边界。"
                : "未检测到场景"}
            </p>
          </div>
        ) : (
          <div className="mx-auto max-w-2xl space-y-2.5">
            {scenes.map((scene) => (
              <SceneCard
                key={scene.index}
                scene={scene}
                active={activeSceneIndex === scene.index}
                borderColor={SCENE_BORDER_COLORS[scene.index % SCENE_BORDER_COLORS.length]}
                onClick={() => setActiveSceneIndex(scene.index)}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
