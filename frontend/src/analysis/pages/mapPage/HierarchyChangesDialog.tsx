/** 层级变更预览弹窗：展示智能重绘建议的层级变更，供用户勾选应用。 */
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"
import type { HierarchyRebuildResult } from "@/api/types"

interface HierarchyChangesDialogProps {
  result: HierarchyRebuildResult | null
  selectedChanges: Set<number>
  applying: boolean
  onSelectAll: () => void
  onSelectNone: () => void
  onToggleChange: (idx: number) => void
  onClose: () => void
  onApply: () => void
}

export function HierarchyChangesDialog({
  result,
  selectedChanges,
  applying,
  onSelectAll,
  onSelectNone,
  onToggleChange,
  onClose,
  onApply,
}: HierarchyChangesDialogProps) {
  if (!result) return null
  return (
    <Dialog open={result !== null} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>层级变更预览</DialogTitle>
          <div className="flex items-center gap-3 text-xs text-muted-foreground pt-1">
            <span className="text-green-600">+{result.summary.added} 新增</span>
            <span className="text-yellow-600">~{result.summary.changed} 变更</span>
            <span className="text-red-600">-{result.summary.removed} 移除</span>
            <span className="mx-1">|</span>
            <span>根节点 {result.summary.old_root_count} → {result.summary.new_root_count}</span>
            {result.summary.scene_analysis_used && <span className="px-1 py-0.5 rounded bg-emerald-100 text-emerald-700 dark:bg-emerald-900 dark:text-emerald-300">场景分析</span>}
            {result.summary.llm_review_used && <span className="px-1 py-0.5 rounded bg-purple-100 text-purple-700 dark:bg-purple-900 dark:text-purple-300">LLM审查</span>}
          </div>
        </DialogHeader>

        <div className="flex-1 overflow-auto border rounded-md">
          <table className="w-full text-xs">
            <thead className="bg-muted/50 sticky top-0">
              <tr>
                <th className="w-8 px-2 py-1.5 text-left">
                  <input
                    type="checkbox"
                    checked={selectedChanges.size === result.changes.length}
                    ref={(el) => { if (el) el.indeterminate = selectedChanges.size > 0 && selectedChanges.size < result.changes.length }}
                    onChange={(e) => {
                      if (e.target.checked) onSelectAll()
                      else onSelectNone()
                    }}
                  />
                </th>
                <th className="px-2 py-1.5 text-left">地点</th>
                <th className="px-2 py-1.5 text-left">原父级</th>
                <th className="w-6 px-1 py-1.5" />
                <th className="px-2 py-1.5 text-left">新父级</th>
                <th className="w-16 px-2 py-1.5 text-left">类型</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {result.changes.map((change, idx) => (
                <tr key={change.location} className={cn("hover:bg-muted/30", !change.auto_select && "opacity-60")}>
                  <td className="px-2 py-1.5">
                    <input
                      type="checkbox"
                      checked={selectedChanges.has(idx)}
                      onChange={() => onToggleChange(idx)}
                    />
                  </td>
                  <td className="px-2 py-1.5 font-medium">
                    {change.location}
                    {change.reason && <span className="block text-[10px] text-muted-foreground font-normal">{change.reason}</span>}
                  </td>
                  <td className="px-2 py-1.5 text-muted-foreground">{change.old_parent ?? "—"}</td>
                  <td className="px-1 py-1.5 text-muted-foreground text-center">→</td>
                  <td className="px-2 py-1.5">{change.new_parent ?? "—"}</td>
                  <td className="px-2 py-1.5">
                    <span className={cn(
                      "px-1.5 py-0.5 rounded text-[10px]",
                      change.change_type === "added" && "bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300",
                      change.change_type === "changed" && "bg-yellow-100 text-yellow-700 dark:bg-yellow-900 dark:text-yellow-300",
                      change.change_type === "removed" && "bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300",
                    )}>
                      {change.change_type === "added" ? "新增" : change.change_type === "changed" ? "变更" : "移除"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <DialogFooter className="flex-row items-center gap-2 sm:flex-row">
          <span className="text-xs text-muted-foreground flex-1">
            已选 {selectedChanges.size} / {result.changes.length} 项
          </span>
          <Button variant="outline" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            size="sm"
            disabled={applying || selectedChanges.size === 0}
            onClick={onApply}
          >
            {applying ? "应用中..." : `应用 ${selectedChanges.size} 项变更`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
