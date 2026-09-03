/**
 * ScenesPage — 剧本场景页。
 *
 * 按章查看该章的剧本场景列表（场景标题/地点/时间/关键对白/角色/事件类型/情绪基调）。
 * 数据来自 analyzer /scenes 端点（LLM 提取优先，规则回退）。
 *
 * 设计语言：warm-editorial——页头 eyebrow + 衬线标题，暖纸卡片。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import { Clapperboard } from "lucide-react"
import {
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
  const sceneCacheRef = useRef(new Map<number, Scene[]>())
  const cacheNovelIdRef = useRef<string | null>(null)
  const loadTokenRef = useRef(0)

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    // 切换小说时清空场景缓存与旧状态，避免跨小说污染
    if (cacheNovelIdRef.current !== novelId) {
      cacheNovelIdRef.current = novelId
      sceneCacheRef.current.clear()
      setScenes([])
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
      setActiveSceneIndex(0)
      setScenesLoading(false)
      return
    }

    fetchChapterScenes(novelId, chapterNum)
      .then((resp) => {
        if (token !== loadTokenRef.current) return
        setScenes(resp.scenes)
        setActiveSceneIndex(0)
        sceneCacheRef.current.set(chapterNum, resp.scenes)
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
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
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
          <span className="text-[11px] text-stone-500 tabular-nums">
            {scenesLoading ? "提取中…" : `${scenes.length} 个场景`}
          </span>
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
                ? "本章尚未分析，无法生成场景数据。前往「分析」页对本章执行分析。"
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
