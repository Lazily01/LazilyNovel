import { useMemo } from "react"
import type { WorldStructureOverride } from "@/api/types"
import { Button } from "@/components/ui/button"
import { ResetIcon } from "./icons"

interface Props {
  overrides: WorldStructureOverride[]
  onDelete: (id: number) => void
}

export default function OverrideHistoryTab({ overrides, onDelete }: Props) {
  const TYPE_LABELS: Record<string, string> = {
    location_region: "区域",
    location_layer: "层",
    location_parent: "父级",
    location_tier: "类型",
    add_portal: "添加传送门",
    delete_portal: "删除传送门",
  }

  const sorted = useMemo(
    () => [...overrides].sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [overrides],
  )

  return (
    <div className="flex-1 overflow-y-auto p-4">
      {sorted.length === 0 && (
        <p className="text-muted-foreground text-xs text-center py-8">暂无覆盖记录</p>
      )}
      <div className="space-y-1">
        {sorted.map((ov) => (
          <div key={ov.id} className="flex items-center gap-2 rounded border px-2 py-1.5">
            <div className="flex-1 min-w-0">
              <div className="text-xs font-medium truncate">{ov.override_key}</div>
              <div className="text-[10px] text-muted-foreground">
                {TYPE_LABELS[ov.override_type] ?? ov.override_type} ·{" "}
                {ov.override_json && Object.keys(ov.override_json).length > 0
                  ? Object.values(ov.override_json).join(", ")
                  : ""}{" "}
                · {ov.created_at}
              </div>
            </div>
            <Button variant="ghost" size="icon-xs" title="删除覆盖" onClick={() => onDelete(ov.id)}>
              <ResetIcon className="size-3.5 text-muted-foreground" />
            </Button>
          </div>
        ))}
      </div>
    </div>
  )
}
