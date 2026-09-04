import { useCallback, useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { TriangleAlert } from "lucide-react"
import { apiFetch } from "@/api/client"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"
import { goWriteChapter, goFixWithAI } from "../lib/mainBridge"
import { errorMessage } from "../../lib/errors";

interface ConflictItem {
  type: string
  severity: string
  description: string
  chapters: number[]
  entity: string
  details: Record<string, unknown>
}

interface ConflictsResponse {
  conflicts: ConflictItem[]
  total: number
  severity_counts: Record<string, number>
  type_counts: Record<string, number>
  checked_chapters?: number[]
}

const SEVERITY_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  "严重": { label: "严重", color: "text-red-600", bg: "bg-red-50 dark:bg-red-950/30" },
  "一般": { label: "一般", color: "text-amber-600", bg: "bg-amber-50 dark:bg-amber-950/30" },
  "提示": { label: "提示", color: "text-blue-600", bg: "bg-blue-50 dark:bg-blue-950/30" },
}

type SeverityFilter = "all" | "严重" | "一般" | "提示"

/** 把冲突条目转成 AI 修复指令（经 pendingChatGen 通道在写作页自动发送） */
function buildFixMessage(c: ConflictItem): string {
  const sentence = typeof c.details.sentence === "string" ? c.details.sentence : ""
  const evidence = c.entity || (typeof c.details.evidence === "string" ? c.details.evidence : "")
  const lines = [
    `一致性检查发现第 ${c.chapters.join("、")} 章存在设定冲突：${c.description}`,
    sentence ? `冲突原句：${sentence}` : "",
    evidence ? `设定依据：${evidence}` : "",
  ].filter(Boolean)
  lines.push(
    `请先阅读第 ${c.chapters[0]} 章原文与相关设定，然后用 rewrite_chapter 整体重写第 ${c.chapters[0]} 章修复该矛盾：保持主要情节和人物性格不变，使叙述与设定一致，修复后简述改动点。`,
  )
  return lines.join("\n")
}

export default function ConflictsPage() {
  const { novelId } = useParams<{ novelId: string }>()

  const [data, setData] = useState<ConflictsResponse | null>(null)
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("all")
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null)

  // 检查范围：start/end 为空 = 全书
  const [rangeStart, setRangeStart] = useState("")
  const [rangeEnd, setRangeEnd] = useState("")

  useEffect(() => {
    if (!novelId) return
    trackEvent("view_conflicts")
    // 切换小说时清空旧结果与展开状态
    setData(null)
    setExpandedIdx(null)
  }, [novelId])

  const handleCheck = useCallback(async () => {
    if (!novelId || checking) return
    setChecking(true)
    setError(null)
    try {
      const body: Record<string, number> = {}
      const s = parseInt(rangeStart, 10)
      const e = parseInt(rangeEnd, 10)
      if (Number.isFinite(s) && s >= 1) body.chapter_start = s
      if (Number.isFinite(e) && e >= 1) body.chapter_end = e
      const res = await apiFetch<ConflictsResponse>(`/novels/${novelId}/conflicts/check`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      setData(res)
    } catch (err) {
      setError(errorMessage(err, "检查失败"))
    } finally {
      setChecking(false)
    }
  }, [novelId, checking, rangeStart, rangeEnd])

  const filteredConflicts = useMemo(() => {
    if (!data) return []
    if (severityFilter === "all") return data.conflicts
    return data.conflicts.filter((c) => c.severity === severityFilter)
  }, [data, severityFilter])

  const toggleExpand = useCallback((idx: number) => {
    setExpandedIdx((prev) => (prev === idx ? null : idx))
  }, [])

  // 闭环①：跳到写作页对应章节看原文
  const handleJumpToChapter = useCallback((c: ConflictItem) => {
    if (!novelId || c.chapters.length === 0) return
    trackEvent("conflict_jump_text")
    goWriteChapter(Number(novelId), c.chapters[0])
  }, [novelId])

  // 闭环②：预填 AI 修复指令跳写作页，由对话 agent 调 rewrite_chapter 修复
  const handleAiFix = useCallback((c: ConflictItem) => {
    if (!novelId || c.chapters.length === 0) return
    trackEvent("conflict_ai_fix")
    goFixWithAI(Number(novelId), c.chapters[0], buildFixMessage(c))
  }, [novelId])

  // 严重度筛选变化时，展开索引指向的冲突会改变，重置展开状态
  useEffect(() => {
    setExpandedIdx(null)
  }, [severityFilter])

  return (
    <div className="flex-1 overflow-auto">
      <div className="mx-auto max-w-3xl space-y-4 p-6">
        {/* 页头：eyebrow + 衬线标题（warm-editorial） */}
        <div className="flex items-end justify-between gap-3 border-b border-stone-100 pb-3.5">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
              工具 · 冲突
            </div>
            <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">一致性检查</h1>
          </div>
          {data && (
            <span className="text-xs text-stone-500">
              <b className="font-display text-sm text-stone-900">{data.total}</b> 个冲突
              {data.checked_chapters && data.checked_chapters.length > 0 && (
                <span className="ml-1">· 已查 {data.checked_chapters.length} 章</span>
              )}
            </span>
          )}
        </div>

        {/* 检查面板 */}
        <div className="space-y-3 rounded-xl border border-stone-200/80 bg-[var(--c-surface)] p-4">
          <div className="flex items-end gap-3">
            <div className="space-y-1">
              <Label htmlFor="range-start" className="text-xs text-stone-500">起始章（留空=第1章）</Label>
              <Input
                id="range-start"
                type="number"
                min={1}
                value={rangeStart}
                onChange={(e) => setRangeStart(e.target.value)}
                className="w-28 rounded-lg border-stone-200 focus:ring-2 focus:ring-emerald-200"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="range-end" className="text-xs text-stone-500">结束章（留空=最后一章）</Label>
              <Input
                id="range-end"
                type="number"
                min={1}
                value={rangeEnd}
                onChange={(e) => setRangeEnd(e.target.value)}
                className="w-28 rounded-lg border-stone-200 focus:ring-2 focus:ring-emerald-200"
              />
            </div>
            <Button onClick={handleCheck} disabled={checking}>
              {checking ? "检查中…" : rangeStart || rangeEnd ? "检查指定章节" : "检查全书"}
            </Button>
          </div>
          <p className="text-xs leading-relaxed text-stone-400">
            AI 对照全书已建立的设定（角色/伏笔/事件/关系），逐章找出叙述矛盾。按章节数量消耗 LLM 额度。
          </p>
        </div>

        {error && (
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {error}
          </div>
        )}

        {/* Summary badges */}
        {data && data.total > 0 && (
          <div className="flex items-center gap-2">
            {Object.entries(data.severity_counts)
              .filter(([, count]) => count > 0)
              .map(([sev, count]) => {
                const cfg = SEVERITY_CONFIG[sev]
                return cfg ? (
                  <span
                    key={sev}
                    className={cn("rounded-full px-2.5 py-0.5 text-xs font-medium", cfg.bg, cfg.color)}
                  >
                    {cfg.label}: <b className="font-display">{count}</b>
                  </span>
                ) : null
              })}
          </div>
        )}

        {/* Severity filter */}
        {data && data.total > 0 && (
          <div className="flex items-center gap-2">
            <span className="text-xs text-stone-400">筛选</span>
            {(["all", "严重", "一般", "提示"] as SeverityFilter[]).map((f) => (
              <Button
                key={f}
                variant={severityFilter === f ? "default" : "outline"}
                size="xs"
                onClick={() => setSeverityFilter(f)}
              >
                {f === "all" ? "全部" : f}
              </Button>
            ))}
          </div>
        )}

        {/* Conflict list */}
        {data === null ? (
          <div className="flex flex-col items-center justify-center gap-3 py-14 text-stone-400">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100">
              <TriangleAlert size={20} strokeWidth={1.5} className="text-stone-400" />
            </div>
            <p className="text-xs">
              点击「检查全书」或指定章节范围，AI 会对照设定找出叙述矛盾。
            </p>
          </div>
        ) : filteredConflicts.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-14 text-stone-400">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50">
              <TriangleAlert size={20} strokeWidth={1.5} className="text-emerald-500" />
            </div>
            <p className="text-xs">
              {data.total === 0 ? "未检测到设定冲突，叙述一致性良好" : "当前筛选无结果"}
            </p>
          </div>
        ) : (
          <div className="space-y-2">
            {filteredConflicts.map((conflict, idx) => {
              const sevCfg = SEVERITY_CONFIG[conflict.severity] ?? SEVERITY_CONFIG["提示"]
              const isExpanded = expandedIdx === idx

              return (
                <div
                  key={idx}
                  className={cn(
                    "cursor-pointer rounded-xl border border-stone-200/80 transition-colors",
                    isExpanded ? "bg-emerald-50/30 border-emerald-200/60" : "hover:bg-emerald-50/20 hover:border-emerald-200/50",
                  )}
                  onClick={() => toggleExpand(idx)}
                >
                  <div className="flex items-start gap-3 p-3.5">
                    <span className="mt-0.5 flex-shrink-0 text-base">⚠️</span>
                    <div className="min-w-0 flex-1">
                      <div className="mb-1 flex items-center gap-2">
                        <span
                          className={cn(
                            "rounded-full px-2 py-0.5 text-[10px] font-medium",
                            sevCfg.bg, sevCfg.color,
                          )}
                        >
                          {sevCfg.label}
                        </span>
                        <span className="ml-auto flex-shrink-0 text-[10px] text-stone-400">
                          第{conflict.chapters.join("/")}章
                        </span>
                      </div>
                      <p className="text-sm leading-relaxed text-stone-700">{conflict.description}</p>
                    </div>
                    <span className="mt-1 flex-shrink-0 text-xs text-stone-400">
                      {isExpanded ? "▾" : "▸"}
                    </span>
                  </div>

                  {isExpanded && (
                    <div className="ml-8 px-3 pb-3 pt-0" onClick={(e) => e.stopPropagation()}>
                      {Object.keys(conflict.details).length > 0 && (
                        <div className="space-y-1 border-t border-stone-100 pt-2 text-xs text-stone-500">
                          {conflict.entity && (
                            <p><span className="font-medium text-stone-600">设定依据:</span> {conflict.entity}</p>
                          )}
                          {Object.entries(conflict.details).map(([key, val]) => (
                            <p key={key}>
                              <span className="font-medium text-stone-600">{key === "sentence" ? "冲突原句" : key === "issue" ? "冲突说明" : key === "evidence" ? "设定依据" : key}:</span>{" "}
                              {String(val)}
                            </p>
                          ))}
                        </div>
                      )}
                      {/* 检查 → 跳原文 / AI 修复 闭环 */}
                      <div className="mt-2.5 flex items-center gap-2 border-t border-stone-100 pt-2.5">
                        <Button
                          size="xs"
                          variant="outline"
                          onClick={() => handleJumpToChapter(conflict)}
                        >
                          跳到原文
                        </Button>
                        <Button
                          size="xs"
                          onClick={() => handleAiFix(conflict)}
                        >
                          AI 一键修复
                        </Button>
                        <span className="ml-auto text-[10px] text-stone-400">
                          修复会整体重写该章，旧版本可恢复
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
