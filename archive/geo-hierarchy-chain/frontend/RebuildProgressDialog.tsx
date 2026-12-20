/** 智能重绘进度弹窗：展示层级优化的实时日志与当前步骤。 */
import { RefreshCw } from "lucide-react"
import { cn } from "@/lib/utils"

interface RebuildProgressDialogProps {
  rebuilding: boolean
  progress: string
  logs: string[]
  logsEndRef: React.RefObject<HTMLDivElement | null>
}

export function RebuildProgressDialog({
  rebuilding,
  progress,
  logs,
  logsEndRef,
}: RebuildProgressDialogProps) {
  if (!rebuilding) return null
  return (
    <>
      <div className="absolute inset-0 z-30 bg-black/40 backdrop-blur-sm" />
      <div className="absolute inset-0 z-40 flex items-center justify-center p-8">
        <div className="w-full max-w-lg rounded-xl border bg-background shadow-2xl">
          {/* Header */}
          <div className="flex items-center gap-3 border-b px-5 py-4">
            <RefreshCw className="h-5 w-5 text-emerald-500 animate-spin" />
            <div>
              <h3 className="font-medium">智能重绘进行中</h3>
              <p className="text-xs text-muted-foreground">
                请勿关闭页面，正在优化地点层级结构...
              </p>
            </div>
          </div>
          {/* Current step */}
          <div className="px-5 py-3 border-b bg-muted/30">
            <div className="flex items-center gap-2">
              <span className="relative flex h-2 w-2">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
              </span>
              <span className="text-sm font-medium text-emerald-600">{progress}</span>
            </div>
          </div>
          {/* Log area */}
          <div className="px-5 py-3 max-h-60 overflow-y-auto font-mono text-xs space-y-0.5">
            {logs.map((log, i) => (
              <div key={i} className={cn(
                "py-0.5",
                log.includes("[完成]") ? "text-green-600" :
                log.includes("[失败]") ? "text-red-500" :
                log.includes("Step") ? "text-emerald-500 font-medium" :
                "text-muted-foreground",
              )}>
                {log}
              </div>
            ))}
            <div ref={logsEndRef} />
          </div>
          {/* Footer hint */}
          <div className="px-5 py-3 border-t text-[10px] text-muted-foreground">
            💡 层级优化使用 Edmonds 增量修复算法，保留 LLM 提取的正确层级关系，仅修复结构问题
          </div>
        </div>
      </div>
    </>
  )
}
