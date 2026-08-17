import { useCallback, useEffect, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { BookOpen, Loader2 } from "lucide-react"
import {
  checkEnvironment,
  clearAnalysisData,
  fetchEntityDictionary,
  fetchNovel,
  fetchPrescanStatus,
  getLatestAnalysisTask,
  patchAnalysisTask,
  retryFailedChapters,
  startAnalysis,
  triggerPrescan,
} from "@/api/client"
import type { EntityDictItem, Novel, PrescanStatus } from "@/api/types"
import { NovelOverviewCard } from "@/components/shared/NovelOverviewCard"
import { useAnalysisStore } from "@/stores/analysisStore"
import { useLlmInfoStore, formatLlmLabel } from "@/stores/llmInfoStore"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { InlineLlmSetup } from "@/components/shared/InlineLlmSetup"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { StatCard } from "./analysisPage/StatCard"
import { PrescanCard } from "./analysisPage/PrescanCard"

export default function AnalysisPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)

  // 「分析」页仅作为未分析时的引导：一旦有分析数据，自动跳到「总概」页。
  useEffect(() => {
    if (!novelId) return
    getLatestAnalysisTask(novelId).then(({ stats: s }) => {
      const hasData = s && ((s.entities ?? 0) > 0 || (s.events ?? 0) > 0)
      if (hasData) {
        navigate(`/overview/${novelId}`, { replace: true })
      }
    }).catch(() => { /* 未分析或无数据 → 留在引导页 */ })
  }, [novelId, navigate])

  // LLM availability check
  const [llmAvailable, setLlmAvailable] = useState<boolean | null>(null)

  // Range analysis
  const [rangeStart, setRangeStart] = useState(1)
  const [rangeEnd, setRangeEnd] = useState(1)
  const [showRangeMode, setShowRangeMode] = useState(false)

  // Re-analysis confirmation
  const [showReanalyzeConfirm, setShowReanalyzeConfirm] = useState(false)

  // Clear data confirmation
  const [showClearConfirm, setShowClearConfirm] = useState(false)
  const [clearing, setClearing] = useState(false)

  // Retry state
  const [retrying, setRetrying] = useState(false)
  const prevRetryProgressRef = useRef<typeof retryProgress>(null)

  // Prescan state
  const [prescanStatus, setPrescanStatus] = useState<PrescanStatus>("pending")
  const [prescanEntityCount, setPrescanEntityCount] = useState(0)
  const [prescanEntities, setPrescanEntities] = useState<EntityDictItem[]>([])
  const [prescanLoading, setPrescanLoading] = useState(false)
  const [prescanExpanded, setPrescanExpanded] = useState(false)
  const prescanPollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  // 当前 novelId 引用：用于在异步回调里判断是否已切换小说（防跨小说污染）
  const novelIdRef = useRef<string | null>(null)
  novelIdRef.current = novelId ?? null

  const {
    task,
    progress,
    currentChapter,
    totalChapters,
    stats,
    stageLabel,
    llmModel: wsLlmModel,
    llmProvider: wsLlmProvider,
    failedChapters,
    retryProgress,
    setTask,
    resetProgress,
    connectWs,
    disconnectWs,
  } = useAnalysisStore()

  // LLM info: prefer real-time WS data, fallback to cached health-check
  const llmInfo = useLlmInfoStore()
  useEffect(() => { llmInfo.fetch(true) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const llmLabel = formatLlmLabel(
    wsLlmModel || llmInfo.model,
    wsLlmProvider || llmInfo.provider,
  )

  const isRunning = task?.status === "running"
  const isPaused = task?.status === "paused"
  const isCompleted = task?.status === "completed" || task?.status === "completed_with_errors"
  const isCompletedWithErrors = task?.status === "completed_with_errors"
  const isCancelled = task?.status === "cancelled"
  const isActive = isRunning || isPaused

  // Reload data when retry completes (retryProgress: non-null → null)
  useEffect(() => {
    const wasRetrying = prevRetryProgressRef.current !== null
    prevRetryProgressRef.current = retryProgress
    if (wasRetrying && retryProgress === null && novelId) {
      // Retry finished — reload task & failed chapters
      getLatestAnalysisTask(novelId).then(({ task: t, stats: s, failed_chapters: fc }) => {
        if (t) setTask(t)
        if (s) useAnalysisStore.setState({ stats: s })
        useAnalysisStore.setState({
          failedChapters: (fc ?? []).map((f) => ({
            chapter: f.chapter_num,
            title: f.title,
            error: f.analysis_error ?? "Unknown error",
            error_type: f.error_type,
          })),
        })
      }).catch(() => {})
    }
  }, [retryProgress, novelId, setTask])

  // Load prescan data (status + entities if completed)
  const loadPrescanData = useCallback(async (nId: string) => {
    try {
      const res = await fetchPrescanStatus(nId)
      if (novelIdRef.current !== nId) return
      setPrescanStatus(res.status)
      setPrescanEntityCount(res.entity_count)
      if (res.status === "completed" && res.entity_count > 0) {
        const dict = await fetchEntityDictionary(nId, undefined, 50)
        if (novelIdRef.current !== nId) return
        setPrescanEntities(dict.data)
      }
    } catch {
      // Prescan API may not exist yet — silently ignore
    }
  }, [])

  const handleTriggerPrescan = useCallback(async () => {
    if (!novelId) return
    setPrescanLoading(true)
    try {
      await triggerPrescan(novelId)
      setPrescanStatus("running")
      setPrescanEntities([])
      setPrescanEntityCount(0)
      setPrescanExpanded(false)
    } catch (err) {
      // 409 means already running
      if (String(err).includes("409")) {
        setPrescanStatus("running")
      }
    } finally {
      setPrescanLoading(false)
    }
  }, [novelId])

  // Track previous novelId to avoid resetting stats when re-entering the same novel
  const prevNovelIdRef = useRef<string | null>(null)

  // Load novel and latest task
  useEffect(() => {
    if (!novelId) return
    let cancelled = false

    const novelChanged = prevNovelIdRef.current !== novelId
    prevNovelIdRef.current = novelId

    // Only reset progress when switching to a different novel.
    // When returning to the same novel, preserve existing stats to avoid
    // flashing zeros while the REST API call fetches the latest state.
    if (novelChanged) {
      resetProgress()
      setTask(null)
      // Reset prescan state for new novel
      setPrescanStatus("pending")
      setPrescanEntityCount(0)
      setPrescanEntities([])
      setPrescanExpanded(false)
    }
    setLoading(true)
    setError(null)

    async function load() {
      try {
        const [n, { task: latestTask, stats: latestStats, failed_chapters: latestFailed, retry_progress: latestRetry }, envCheck] = await Promise.all([
          fetchNovel(novelId!),
          getLatestAnalysisTask(novelId!),
          checkEnvironment().catch(() => null),
        ])
        if (!cancelled && envCheck) {
          // LLM 可用性：主应用「AI 模型设置」是否已配置激活的文本端点
          setLlmAvailable(Boolean(envCheck.endpoint_configured || envCheck.llm_model))
          // Force-refresh LLM info store with latest data
          useLlmInfoStore.getState().fetch(true)
        }
        if (cancelled) return
        setNovel(n)
        setRangeEnd(n.total_chapters)
        if (latestTask) {
          setTask(latestTask)
          // Load failed chapters from REST
          if (latestFailed && latestFailed.length > 0) {
            useAnalysisStore.setState({
              failedChapters: latestFailed.map((fc) => ({
                chapter: fc.chapter_num,
                title: fc.title,
                error: fc.analysis_error ?? "Unknown error",
                error_type: fc.error_type,
              })),
            })
          }
          if (latestTask.status === "running" || latestTask.status === "paused") {
            // Initialize progress + stats from REST before WS connects
            const total = latestTask.chapter_end - latestTask.chapter_start + 1
            const done = latestTask.current_chapter - latestTask.chapter_start
            // Merge stats: prefer REST stats if they are more up-to-date
            const currentStats = useAnalysisStore.getState().stats
            const restHasMore = latestStats && (
              latestStats.entities + latestStats.relations + latestStats.events
              > currentStats.entities + currentStats.relations + currentStats.events
            )
            useAnalysisStore.setState({
              currentChapter: latestTask.current_chapter,
              totalChapters: total,
              progress: total > 0 ? Math.round((done / total) * 100) : 0,
              ...(restHasMore ? { stats: latestStats } : {}),
            })
            connectWs(novelId!)
          } else if ((latestTask.status === "completed" || latestTask.status === "completed_with_errors") && latestStats) {
            // Show final stats for completed tasks
            const total = latestTask.chapter_end - latestTask.chapter_start + 1
            useAnalysisStore.setState({
              currentChapter: latestTask.chapter_end,
              totalChapters: total,
              progress: 100,
              stats: latestStats,
            })
            // Restore retry progress from REST and reconnect WS
            if (latestRetry) {
              useAnalysisStore.setState({
                retryProgress: {
                  total: latestRetry.total,
                  done: latestRetry.done,
                  currentChapter: latestRetry.current_chapter,
                },
              })
              connectWs(novelId!)
            }
          }
        } else if (novelChanged) {
          // No task exists for this novel — ensure clean state
          resetProgress()
          setTask(null)
        }
        // Non-blocking prescan load
        loadPrescanData(novelId!)
      } catch (err) {
        if (!cancelled) setError(String(err))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    load()
    return () => {
      cancelled = true
      disconnectWs()
    }
  }, [novelId, setTask, connectWs, disconnectWs, resetProgress, loadPrescanData])

  // Poll prescan status when running
  useEffect(() => {
    if (prescanStatus !== "running" || !novelId) {
      if (prescanPollRef.current) {
        clearInterval(prescanPollRef.current)
        prescanPollRef.current = null
      }
      return
    }

    prescanPollRef.current = setInterval(async () => {
      try {
        const res = await fetchPrescanStatus(novelId)
        if (novelIdRef.current !== novelId) return
        setPrescanStatus(res.status)
        setPrescanEntityCount(res.entity_count)
        if (res.status === "completed" || res.status === "failed") {
          if (prescanPollRef.current) {
            clearInterval(prescanPollRef.current)
            prescanPollRef.current = null
          }
          if (res.status === "completed" && res.entity_count > 0) {
            const dict = await fetchEntityDictionary(novelId, undefined, 50)
            if (novelIdRef.current !== novelId) return
            setPrescanEntities(dict.data)
          }
        }
      } catch {
        // ignore polling errors
      }
    }, 3000)

    return () => {
      if (prescanPollRef.current) {
        clearInterval(prescanPollRef.current)
        prescanPollRef.current = null
      }
    }
  }, [prescanStatus, novelId])

  // Re-sync task status when page becomes visible (e.g. after laptop wake)
  useEffect(() => {
    if (!novelId) return

    function handleVisibilityChange() {
      if (document.visibilityState !== "visible") return
      // Re-fetch task status and reconnect WS if needed
      getLatestAnalysisTask(novelId!).then(({ task: latestTask, stats: latestStats }) => {
        if (novelIdRef.current !== novelId) return
        if (latestTask) {
          setTask(latestTask)
          if (latestTask.status === "running" || latestTask.status === "paused") {
            const total = latestTask.chapter_end - latestTask.chapter_start + 1
            const done = latestTask.current_chapter - latestTask.chapter_start
            useAnalysisStore.setState({
              currentChapter: latestTask.current_chapter,
              totalChapters: total,
              progress: total > 0 ? Math.round((done / total) * 100) : 0,
              ...(latestStats ? { stats: latestStats } : {}),
            })
            connectWs(novelId!)
          }
        }
      }).catch(() => { /* ignore */ })
    }

    document.addEventListener("visibilitychange", handleVisibilityChange)
    return () => document.removeEventListener("visibilitychange", handleVisibilityChange)
  }, [novelId, setTask, connectWs])

  const doStartAnalysis = useCallback(
    async (force = false) => {
      if (!novelId || !novel) return
      setStarting(true)
      setError(null)
      resetProgress()
      try {
        const req = showRangeMode
          ? { chapter_start: rangeStart, chapter_end: rangeEnd, force }
          : { force }
        const { task_id } = await startAnalysis(novelId, req)
        setTask({
          id: task_id,
          novel_id: novelId,
          status: "running",
          chapter_start: showRangeMode ? rangeStart : 1,
          chapter_end: showRangeMode ? rangeEnd : novel.total_chapters,
          current_chapter: showRangeMode ? rangeStart : 1,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        })
        connectWs(novelId)
      } catch (err) {
        setError(String(err))
      } finally {
        setStarting(false)
      }
    },
    [novelId, novel, showRangeMode, rangeStart, rangeEnd, setTask, connectWs, resetProgress],
  )

  const handleStartAnalysis = useCallback(
    async (force = false) => {
      if (!novelId || !novel) return
      doStartAnalysis(force)
    },
    [novelId, novel, doStartAnalysis],
  )

  const handlePause = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "paused")
      // Optimistic UI update — don't wait for WS broadcast
      setTask({ ...task, status: "paused" })
    } catch (err) {
      setError(String(err))
    }
  }, [task, setTask])

  const handleResume = useCallback(async () => {
    if (!task || !novelId) return
    try {
      await patchAnalysisTask(task.id, "running")
      setTask({ ...task, status: "running" })
      connectWs(novelId)
    } catch (err) {
      setError(String(err))
    }
  }, [task, novelId, setTask, connectWs])

  const handleCancel = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "cancelled")
      setTask({ ...task, status: "cancelled" })
    } catch (err) {
      setError(String(err))
    }
  }, [task, setTask])

  const handleReanalyze = useCallback(() => {
    setShowReanalyzeConfirm(true)
  }, [])

  const confirmReanalyze = useCallback(() => {
    setShowReanalyzeConfirm(false)
    handleStartAnalysis(true)
  }, [handleStartAnalysis])

  const handleClearData = useCallback(async () => {
    if (!novelId) return
    setClearing(true)
    setError(null)
    try {
      await clearAnalysisData(novelId)
      // Reset all local state
      setTask(null)
      resetProgress()
      setShowClearConfirm(false)
    } catch (err) {
      setError(String(err))
    } finally {
      setClearing(false)
    }
  }, [novelId, setTask, resetProgress])

  if (loading) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-muted-foreground">
        <Loader2 size={22} className="animate-spin text-emerald-500" />
        <p className="text-sm">正在加载分析数据…</p>
      </div>
    )
  }

  if (!novel) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4">
        <BookOpen size={28} strokeWidth={1.5} className="text-stone-300" />
        <p className="text-muted-foreground text-sm">未找到该小说</p>
        <Button variant="outline" onClick={() => navigate("/")}>
          返回书架
        </Button>
      </div>
    )
  }

  // 页面状态徽章（卡片层级的第一层：一眼看出当前状态）
  const statusBadge = (() => {
    if (isActive) {
      return isRunning
        ? { label: "分析中", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" }
        : { label: "已暂停", cls: "bg-amber-50 text-amber-700 border-amber-200" }
    }
    if (isCompletedWithErrors) {
      return { label: "部分失败", cls: "bg-amber-50 text-amber-700 border-amber-200" }
    }
    if (isCompleted) {
      return { label: "已完成", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" }
    }
    if (isCancelled) {
      return { label: "已取消", cls: "bg-stone-100 text-stone-500 border-stone-200" }
    }
    return { label: "未分析", cls: "bg-stone-100 text-stone-500 border-stone-200" }
  })()

  return (
    <div className="mx-auto max-w-3xl overflow-auto p-6 sm:p-8 h-full">
      {/* 页头：eyebrow + 衬线大标题 + 状态（warm-editorial 排版节奏） */}
      <div className="mb-6">
        <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
          作品分析
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-3">
          <h1 className="font-display text-2xl sm:text-[28px] font-bold leading-tight text-stone-900">
            {novel.title}
          </h1>
          <span className={`shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${statusBadge.cls}`}>
            {statusBadge.label}
          </span>
        </div>
        <p className="mt-2 text-sm text-stone-500">
          共 {novel.total_chapters} 章 &middot;{" "}
          {novel.total_words.toLocaleString()} 字 &middot; 逐章提取人物、关系、地点、事件
        </p>
      </div>

      {/* 简介 + 实体统计（synopsis 前端化：选书后在此展示/生成简介） */}
      <NovelOverviewCard novel={novel} novelId={novelId ?? ""} />

      {/* Prescan card */}
      <PrescanCard
        status={prescanStatus}
        entityCount={prescanEntityCount}
        entities={prescanEntities}
        loading={prescanLoading}
        expanded={prescanExpanded}
        llmLabel={llmLabel}
        onToggleExpand={() => setPrescanExpanded((v) => !v)}
        onTrigger={handleTriggerPrescan}
      />

      {error && (
        <div className="mb-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700 dark:border-red-800 dark:bg-red-900/20 dark:text-red-400">
          {error}
        </div>
      )}

      {llmAvailable === false && !isActive && (
        <div className="mb-4">
          <InlineLlmSetup onReady={() => {
            setLlmAvailable(true)
          }} />
        </div>
      )}

      {/* Running / Paused state */}
      {isActive && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              {isRunning && (
                <span className="inline-block size-2 animate-pulse rounded-full bg-green-500" />
              )}
              {isPaused && (
                <span className="inline-block size-2 rounded-full bg-yellow-500" />
              )}
              {isRunning ? "正在分析" : "已暂停"}
              {llmLabel && (
                <Badge variant="outline" className="ml-2 text-xs font-normal">
                  {llmLabel}
                </Badge>
              )}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {/* 进度可视化：阶段标签 + 大进度条 + 章节刻度 */}
            <div>
              <div className="mb-1.5 flex items-center justify-between text-sm">
                <span className="text-muted-foreground">
                  第 <span className="text-foreground font-semibold">{currentChapter}</span> / {totalChapters} 章
                </span>
                <span className="text-lg font-bold tabular-nums">{progress}%</span>
              </div>
              <Progress value={progress} className="h-2.5" />
              {/* 阶段标签：当前提取阶段的可视化提示 */}
              <div className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
                {stageLabel && (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">
                    <span className="size-1.5 animate-pulse rounded-full bg-emerald-500" />
                    {stageLabel}
                  </span>
                )}
              </div>
            </div>

            <div className="grid grid-cols-3 gap-4 text-center">
              <StatCard label="实体" value={stats.entities} />
              <StatCard label="关系" value={stats.relations} />
              <StatCard label="事件" value={stats.events} />
            </div>

            <div className="flex gap-2">
              {isRunning && (
                <>
                  <Button variant="outline" onClick={handlePause}>
                    暂停
                  </Button>
                  <Button variant="destructive" onClick={handleCancel}>
                    取消
                  </Button>
                </>
              )}
              {isPaused && (
                <>
                  <Button onClick={handleResume}>继续</Button>
                  <Button variant="destructive" onClick={handleCancel}>
                    取消
                  </Button>
                </>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Completed state */}
      {isCompleted && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <span className={`inline-block size-2 rounded-full ${isCompletedWithErrors ? "bg-yellow-500" : "bg-emerald-500"}`} />
              {isCompletedWithErrors ? "分析完成（部分章节失败）" : "分析完成"}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-3 gap-4 text-center">
              <StatCard label="实体" value={stats.entities} />
              <StatCard label="关系" value={stats.relations} />
              <StatCard label="事件" value={stats.events} />
            </div>
            <p className="text-muted-foreground text-sm">
              已分析第 {task?.chapter_start} - {task?.chapter_end} 章
            </p>
            <div className="flex gap-2">
              <Button variant="outline" onClick={handleReanalyze}>
                重新分析
              </Button>
              <Button
                variant="destructive"
                onClick={() => setShowClearConfirm(true)}
              >
                清除所有数据
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Cancelled state */}
      {isCancelled && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <span className="inline-block size-2 rounded-full bg-gray-400" />
              分析已取消
            </CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-muted-foreground mb-4 text-sm">
              已在第 {task?.current_chapter} 章停止。已完成的分析数据已保留。
            </p>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => setShowClearConfirm(true)}
            >
              清除所有数据
            </Button>
          </CardContent>
        </Card>
      )}

      {/* Failed chapters */}
      {failedChapters.length > 0 && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle className="flex items-center justify-between">
              <span>失败章节 ({failedChapters.length})</span>
              {!isActive && novelId && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={retrying || retryProgress !== null || llmAvailable === false}
                  onClick={async () => {
                    setRetrying(true)
                    connectWs(novelId)
                    try {
                      await retryFailedChapters(novelId)
                    } catch (err) {
                      setError(`重试失败: ${String(err)}`)
                    } finally {
                      setRetrying(false)
                    }
                  }}
                >
                  {retryProgress
                    ? `重试中 ${retryProgress.done}/${retryProgress.total} (第${retryProgress.currentChapter}章)`
                    : retrying ? "重试中..." : "重试失败章节"}
                </Button>
              )}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2">
              {failedChapters.map((fc) => (
                <li
                  key={fc.chapter}
                  className="flex items-center justify-between rounded-md border p-2 text-sm"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="shrink-0">第 {fc.chapter} 章</span>
                    {fc.title && (
                      <span className="text-muted-foreground truncate text-xs">{fc.title}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 shrink-0 ml-2">
                    {fc.error_type && (
                      <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${
                        fc.error_type === "content_policy"
                          ? "bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-400"
                          : fc.error_type === "timeout"
                            ? "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-400"
                            : "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400"
                      }`}>
                        {fc.error_type === "content_policy" ? "内容审核"
                          : fc.error_type === "timeout" ? "超时"
                          : fc.error_type === "parse_error" ? "解析失败"
                          : fc.error_type === "http_error" ? "HTTP错误"
                          : "未知错误"}
                      </span>
                    )}
                    <span
                      className="text-muted-foreground max-w-[200px] truncate text-xs"
                      title={fc.error}
                    >
                      {fc.error}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {/* Start analysis panel：未分析时是引导式空状态，已分析时是低调的继续入口 */}
      {!isActive && (
        <Card className={isCompleted || isCancelled || failedChapters.length > 0 ? "" : "border-emerald-200/70 bg-emerald-50/20"}>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              {progress === 0 && !isCompleted && !isCancelled ? (
                <>
                  <SparklesIcon className="size-4 text-emerald-500" />
                  开始分析你的小说
                </>
              ) : (
                "继续分析"
              )}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {progress === 0 && !isCompleted && !isCancelled && (
              /* 未分析空状态：两步流程引导 */
              <div className="space-y-2.5">
                <div className="flex items-start gap-3">
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-[11px] font-bold text-emerald-700">1</span>
                  <p className="text-sm text-stone-600">
                    <b className="font-medium text-stone-800">实体预扫描</b>（推荐）——先快速扫一遍全书，锁定人物、地名的标准名，让后续提取更准确。在上方卡片点「开始扫描」。
                  </p>
                </div>
                <div className="flex items-start gap-3">
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-[11px] font-bold text-emerald-700">2</span>
                  <p className="text-sm text-stone-600">
                    <b className="font-medium text-stone-800">逐章分析</b>——AI 逐章提取人物、关系、地点、事件、物品、组织。已完成的章节会自动跳过，随时可暂停续跑。
                  </p>
                </div>
              </div>
            )}
            {!(progress === 0 && !isCompleted && !isCancelled) && (
              <p className="text-muted-foreground text-sm">
                使用 AI 逐章分析小说，提取人物、关系、地点、事件、物品、组织等结构化信息。已完成的章节将自动跳过。
              </p>
            )}

            {/* Range toggle */}
            <div className="flex items-center gap-2">
              <label className="text-sm">
                <input
                  type="checkbox"
                  checked={showRangeMode}
                  onChange={(e) => setShowRangeMode(e.target.checked)}
                  className="mr-2"
                />
                指定章节范围
              </label>
            </div>

            {showRangeMode && (
              <div className="flex items-end gap-3">
                <div className="space-y-1">
                  <Label htmlFor="range-start">起始章</Label>
                  <Input
                    id="range-start"
                    type="number"
                    min={1}
                    max={novel.total_chapters}
                    value={rangeStart}
                    onChange={(e) => setRangeStart(Number(e.target.value))}
                    className="w-24"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="range-end">结束章</Label>
                  <Input
                    id="range-end"
                    type="number"
                    min={1}
                    max={novel.total_chapters}
                    value={rangeEnd}
                    onChange={(e) => setRangeEnd(Number(e.target.value))}
                    className="w-24"
                  />
                </div>
                <span className="text-muted-foreground pb-2 text-sm">
                  / 共 {novel.total_chapters} 章
                </span>
              </div>
            )}

            <div className="flex items-center gap-3">
              <Button
                onClick={() => handleStartAnalysis(false)}
                disabled={starting || isActive || llmAvailable === false}
              >
                {starting ? "启动中..." : "开始分析"}
              </Button>
              {(isCompleted || isCancelled) && (
                <Button variant="outline" onClick={handleReanalyze}>
                  强制重新分析
                </Button>
              )}
              {/* Time estimate */}
              {novel && llmAvailable !== false && !isActive && !isCompleted && (() => {
                const chapters = novel.total_chapters
                const isCloud = llmInfo.provider === "openai"
                const secPerChapter = isCloud ? 5 : 30
                const totalMin = Math.ceil((chapters * secPerChapter) / 60)
                return (
                  <span className="text-xs text-muted-foreground">
                    预计需要 {totalMin < 60 ? `${totalMin} 分钟` : `${Math.floor(totalMin / 60)} 小时 ${totalMin % 60} 分钟`}
                    {isCloud ? "（云端）" : "（本地）"}
                  </span>
                )
              })()}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Re-analyze confirmation dialog */}
      <AlertDialog
        open={showReanalyzeConfirm}
        onOpenChange={setShowReanalyzeConfirm}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认重新分析</AlertDialogTitle>
            <AlertDialogDescription>
              将重新分析所选范围内的所有章节（包括已完成的），现有分析数据将被覆盖。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={confirmReanalyze}>
              确认重新分析
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Clear data confirmation dialog */}
      <AlertDialog
        open={showClearConfirm}
        onOpenChange={setShowClearConfirm}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认清除所有分析数据</AlertDialogTitle>
            <AlertDialogDescription>
              此操作将删除该小说的所有分析结果，包括：章节提取数据、世界结构、地图布局缓存、用户坐标覆盖、分析任务记录。小说文本本身不会被删除。此操作不可撤销。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={clearing}>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleClearData}
              disabled={clearing}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {clearing ? "清除中..." : "确认清除"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

/** 星形图标（引导空状态用，避免额外 lucide import） */
function SparklesIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" />
    </svg>
  )
}

