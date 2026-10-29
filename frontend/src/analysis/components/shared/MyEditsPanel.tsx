import { useState } from "react"
import type { EntityOverride } from "@/api/types"
import { Button } from "@/components/ui/button"
import { toast } from "sonner"

interface Props {
  /**
   * 修正记录由宿主持有，本组件不自己取数。
   * 理由：宿主还要用它渲染「我的修正」徽标的计数，两边各自取一次会让
   * 计数与列表不同步（在列表里撤销一条后，徽标还停在旧数字）。
   */
  overrides: EntityOverride[]
  /**
   * 宿主取数是否失败。失败时**不能**落到「还没有手动修正」的空态 ——
   * 那等于把「加载失败」谎报成「没有数据」。
   */
  loadFailed?: boolean
  /** 执行撤销。失败请抛错，由本组件负责提示。 */
  onUndo: (id: number) => Promise<void>
  /** 可选：点击记录打开对应实体档案。 */
  onOpenEntity?: (name: string) => void
}

const LABELS: Record<string, string> = {
  alias_merge: "合并",
  alias_split: "拆分",
  entity_rename: "改名",
  concept_rename: "概念改名",
  concept_recategory: "概念改类",
  concept_delete: "概念删除",
}

/** 「我的修正」列表 —— 全部人工修正（别名合并/拆分、改名、概念改动），逐条可撤销。 */
export function MyEditsPanel({ overrides, loadFailed, onUndo, onOpenEntity }: Props) {
  const [busyId, setBusyId] = useState<number | null>(null)

  async function undo(id: number) {
    setBusyId(id)
    try {
      await onUndo(id)
    } catch {
      // 之前无 catch：撤销失败时按钮转一圈就复原，用户以为没点到。
      toast.error("撤销失败，请重试")
    } finally {
      setBusyId(null)
    }
  }

  if (loadFailed && overrides.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-red-300 bg-red-50/40 px-4 py-6 text-center">
        <p className="text-sm text-red-600">修正记录加载失败。</p>
        <p className="mt-1 text-xs text-stone-500">
          这不代表没有修正记录 —— 请重试或检查后端连接。
        </p>
      </div>
    )
  }

  if (overrides.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-[var(--c-border)] px-4 py-6 text-center text-sm text-stone-400">
        还没有人工修正记录。在世界结构编辑器里合并别名、改名后，记录会出现在这里。
      </p>
    )
  }

  return (
    <div className="space-y-2">
      <p className="text-[11px] text-stone-400">
        共 {overrides.length} 条修正，均可撤销，不影响原文数据。
      </p>
      {overrides.map((o) => {
        const j = o.override_json
        const kind = o.override_type
        const label = LABELS[kind] ?? kind
        const badgeCls =
          kind === "alias_merge"
            ? "bg-[var(--c-surface-soft)] text-stone-600"
            : kind === "concept_delete"
              ? "bg-red-50 text-red-700"
              : kind === "alias_split"
                ? "border border-[var(--c-border)] text-stone-500"
                : "bg-[var(--c-brand-faint)] text-emerald-700"
        const target =
          kind === "alias_merge"
            ? j.canonical
            : kind === "entity_rename"
              ? (j.to ?? o.override_key)
              : o.override_key
        const detail =
          kind === "alias_merge"
            ? (j.members ?? []).join(" · ")
            : kind === "entity_rename"
              ? `${o.override_key} → ${j.to ?? ""}`
              : kind === "concept_rename"
                ? `${o.override_key} → ${j.to ?? ""}`
                : kind === "concept_recategory"
                  ? `${o.override_key} · 分类 → ${j.to ?? ""}`
                  : kind === "concept_delete"
                    ? `已删除：${o.override_key}`
                    : `${j.source ?? ""} ✂ ${(j.aliases ?? []).join(" · ")}`

        return (
          <div
            key={o.id}
            className="flex items-center gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5 text-xs"
          >
            <span className={`shrink-0 rounded-full px-2 py-px text-[11px] ${badgeCls}`}>
              {label}
            </span>
            <button
              type="button"
              className="min-w-0 max-w-[38%] shrink-0 truncate text-left font-medium text-stone-800 hover:underline disabled:no-underline disabled:opacity-70"
              onClick={() => target && onOpenEntity?.(target)}
              disabled={!target || !onOpenEntity}
            >
              {target ?? "（独立实体）"}
            </button>
            <span className="min-w-0 flex-1 truncate text-stone-500">{detail}</span>
            <span className="shrink-0 text-[11px] tabular-nums text-stone-400">
              {o.created_at?.slice(0, 10)}
            </span>
            <Button
              variant="ghost"
              size="sm"
              className="h-6 shrink-0 px-2 text-[11px]"
              onClick={() => undo(o.id)}
              disabled={busyId === o.id}
            >
              {busyId === o.id ? "…" : "撤销"}
            </Button>
          </div>
        )
      })}
    </div>
  )
}
