import { useCallback, useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { apiFetch } from "@/api/client"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { cn } from "@/lib/utils"
import { trackEvent } from "@/lib/tracker"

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
      setError(err instanceof Error ? err.message : "检查失败")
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

  return (
    <div className="flex-1 overflow-auto">
      <div className="max-w-3xl mx-auto p-6 space-y-4">
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-medium">设定冲突检测</h1>
          {data && (
            <span className="text-xs text-muted-foreground">
              共 {data.total} 个冲突
              {data.checked_chapters && data.checked_chapters.length > 0 && (
                <span className="ml-1">· 已查 {data.checked_chapters.length} 章</span>
              )}
            </span>
          )}
        </div>

        {/* 检查面板：按章节 / 全书 */}
        <div className="border rounded-lg p-4 space-y-3">
          <div className="flex items-end gap-3">
            <div className="space-y-1">
              <Label htmlFor="range-start" className="text-xs">起始章（留空=第1章）</Label>
              <Input
                id="range-start"
                type="number"
                min={1}
                value={rangeStart}
                onChange={(e) => setRangeStart(e.target.value)}
                className="w-28"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="range-end" className="text-xs">结束章（留空=最后一章）</Label>
              <Input
                id="range-end"
                type="number"
                min={1}
                value={rangeEnd}
                onChange={(e) => setRangeEnd(e.target.value)}
                className="w-28"
              />
            </div>
            <Button onClick={handleCheck} disabled={checking}>
              {checking ? "检查中…" : rangeStart || rangeEnd ? "检查指定章节" : "检查全书"}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            AI 对照全书已建立的设定（角色/伏笔/事件/关系），逐章找出叙述矛盾。按章节数量消耗 LLM 额度。
          </p>
        </div>

        {error && (
          <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {error}
          </div>
        )}

        {/* Summary badges */}
        {data && data.total > 0 && (
          <div className="flex items-center gap-3">
            {Object.entries(data.severity_counts)
              .filter(([, count]) => count > 0)
              .map(([sev, count]) => {
                const cfg = SEVERITY_CONFIG[sev]
                return cfg ? (
                  <span
                    key={sev}
                    className={cn("text-xs px-2 py-1 rounded", cfg.bg, cfg.color)}
                  >
                    {cfg.label}: {count}
                  </span>
                ) : null
              })}
          </div>
        )}

        {/* Severity filter */}
        {data && data.total > 0 && (
          <div className="flex items-center gap-2">
            <span className="text-xs text-muted-foreground">筛选</span>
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
          <div className="text-center py-12">
            <p className="text-muted-foreground">
              点击「检查全书」或指定章节范围，AI 会对照设定找出叙述矛盾。
            </p>
          </div>
        ) : filteredConflicts.length === 0 ? (
          <div className="text-center py-12">
            <p className="text-muted-foreground">
              {data.total === 0 ? "未检测到设定冲突" : "当前筛选无结果"}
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
                    "border rounded-lg transition-colors cursor-pointer",
                    isExpanded ? "bg-muted/30" : "hover:bg-muted/20",
                  )}
                  onClick={() => toggleExpand(idx)}
                >
                  <div className="flex items-start gap-3 p-3">
                    <span className="text-base flex-shrink-0 mt-0.5">⚠️</span>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 mb-1">
                        <span
                          className={cn(
                            "text-[10px] px-1.5 py-0.5 rounded font-medium",
                            sevCfg.bg, sevCfg.color,
                          )}
                        >
                          {sevCfg.label}
                        </span>
                        <span className="text-[10px] text-muted-foreground ml-auto flex-shrink-0">
                          第{conflict.chapters.join("/")}章
                        </span>
                      </div>
                      <p className="text-sm leading-relaxed">{conflict.description}</p>
                    </div>
                    <span className="text-muted-foreground text-xs mt-1 flex-shrink-0">
                      {isExpanded ? "▾" : "▸"}
                    </span>
                  </div>

                  {isExpanded && Object.keys(conflict.details).length > 0 && (
                    <div className="px-3 pb-3 pt-0 ml-8">
                      <div className="text-xs text-muted-foreground space-y-1 border-t pt-2">
                        {conflict.entity && (
                          <p><span className="font-medium">设定依据:</span> {conflict.entity}</p>
                        )}
                        {Object.entries(conflict.details).map(([key, val]) => (
                          <p key={key}>
                            <span className="font-medium">{key === "sentence" ? "冲突原句" : key === "issue" ? "冲突说明" : key === "evidence" ? "设定依据" : key}:</span>{" "}
                            {String(val)}
                          </p>
                        ))}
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
