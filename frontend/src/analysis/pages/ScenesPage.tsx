/**
 * ScenesPage — 剧本场景页。
 *
 * 从阅读页（已删）抽出：按章查看该章的剧本场景列表
 * （场景标题/地点/时间/关键对白/角色/事件类型/情绪基调）。
 * 数据来自 analyzer /scenes 端点（LLM 提取优先，规则回退）。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { useParams } from "react-router-dom"
import {
  fetchChapterScenes,
  fetchChapters,
  fetchNovel,
} from "@/api/client"
import type { Chapter, Novel, Scene } from "@/api/types"
import { SceneCard, SCENE_BORDER_COLORS } from "@/components/shared/ScenePanel"

export default function ScenesPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [novel, setNovel] = useState<Novel | null>(null)
  const [chapters, setChapters] = useState<Chapter[]>([])
  const [currentChapterNum, setCurrentChapterNum] = useState<number | null>(null)
  const [scenes, setScenes] = useState<Scene[]>([])
  const [loading, setLoading] = useState(true)
  const [scenesLoading, setScenesLoading] = useState(false)
  const [sceneError, setSceneError] = useState(false)
  const [activeSceneIndex, setActiveSceneIndex] = useState(0)
  const sceneCacheRef = useRef(new Map<number, Scene[]>())

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    Promise.all([
      fetchNovel(novelId).catch(() => null),
      fetchChapters(novelId).catch(() => ({ chapters: [] as Chapter[] })),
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
        setScenes(resp.scenes)
        setActiveSceneIndex(0)
        sceneCacheRef.current.set(chapterNum, resp.scenes)
      })
      .catch(() => {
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
      <div className="flex h-full items-center justify-center text-muted-foreground">
        加载章节…
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {/* 章节选择器 */}
      <div className="flex shrink-0 items-center gap-2 border-b px-4 py-2 overflow-x-auto">
        <span className="text-xs text-muted-foreground shrink-0">章节</span>
        <select
          className="h-7 rounded-md border bg-background px-2 text-xs"
          value={currentChapterNum ?? ""}
          onChange={(e) => setCurrentChapterNum(Number(e.target.value))}
        >
          {chapters.map((ch) => (
            <option key={ch.chapter_num} value={ch.chapter_num}>
              {ch.title || `第${ch.chapter_num}章`}
            </option>
          ))}
        </select>
        <span className="ml-auto text-xs text-muted-foreground shrink-0">
          {scenesLoading ? "加载中…" : `${scenes.length} 个场景`}
        </span>
      </div>

      {/* 场景列表 */}
      <div className="flex-1 overflow-y-auto p-4">
        {sceneError ? (
          <p className="text-sm text-destructive">场景加载失败，请重试</p>
        ) : scenesLoading ? (
          <p className="text-sm text-muted-foreground">正在提取场景…</p>
        ) : scenes.length === 0 ? (
          <div className="text-center py-12">
            <p className="text-sm text-muted-foreground">
              {novel && novel.total_chapters > 0
                ? "本章尚未分析，无法生成场景数据。前往「分析」页对本章执行分析。"
                : "未检测到场景"}
            </p>
          </div>
        ) : (
          <div className="mx-auto max-w-2xl space-y-2">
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
