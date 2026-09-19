import type { WorldStructureOverride, WorldStructurePortal } from "@/api/types"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { cn } from "@/lib/utils"
import XIcon, { ResetIcon } from "./icons"

interface NewPortalState {
  name: string
  source_layer: string
  source_location: string
  target_layer: string
  target_location: string
  is_bidirectional: boolean
}

interface Props {
  portals: WorldStructurePortal[]
  layers: { id: string; name: string }[]
  pendingAdds: WorldStructurePortal[]
  pendingDeletes: Set<string>
  overriddenKeys: Set<string>
  overrides: WorldStructureOverride[]
  newPortal: NewPortalState
  onNewPortalChange: (v: NewPortalState) => void
  onAddPortal: () => void
  onDeletePortal: (name: string) => void
  onDeleteOverride: (id: number) => void
}

export default function PortalEditor({
  portals,
  layers,
  pendingAdds,
  pendingDeletes,
  overriddenKeys,
  overrides,
  newPortal,
  onNewPortalChange,
  onAddPortal,
  onDeletePortal,
  onDeleteOverride,
}: Props) {
  return (
    <div className="flex-1 overflow-y-auto p-4">
      <h4 className="text-xs font-medium mb-2">已有传送门</h4>
      <div className="space-y-1 mb-4">
        {portals.length === 0 && pendingAdds.length === 0 && (
          <p className="text-muted-foreground text-xs text-center py-4">暂无传送门</p>
        )}
        {portals.map((portal) => {
          const isDeleted = pendingDeletes.has(portal.name)
          const isOverridden = overriddenKeys.has(`add_portal:${portal.name}`)
          const overrideItem = isOverridden
            ? overrides.find((o) => o.override_type === "add_portal" && o.override_key === portal.name)
            : null
          const srcLayer = layers.find((l) => l.id === portal.source_layer)
          const tgtLayer = layers.find((l) => l.id === portal.target_layer)

          return (
            <div
              key={portal.name}
              className={cn(
                "flex items-center gap-2 rounded border px-2 py-1.5",
                isDeleted && "opacity-30 line-through",
                isOverridden && "border-amber-300 bg-amber-50 dark:bg-amber-950/20",
              )}
            >
              <div className="min-w-0 flex-1">
                <div className="text-xs font-medium truncate">
                  {portal.name} {portal.is_bidirectional ? "(双向)" : "(单向)"}
                </div>
                <div className="text-[10px] text-muted-foreground truncate">
                  {srcLayer?.name ?? portal.source_layer}
                  {portal.source_location ? `(${portal.source_location})` : ""} →{" "}
                  {tgtLayer?.name ?? portal.target_layer}
                  {portal.target_location ? `(${portal.target_location})` : ""}
                </div>
              </div>
              {isOverridden && <span className="text-[10px] text-amber-600 flex-shrink-0">已修改</span>}
              {isOverridden && overrideItem && (
                <Button variant="ghost" size="icon-xs" title="重置" onClick={() => onDeleteOverride(overrideItem.id)}>
                  <ResetIcon className="size-3.5 text-muted-foreground" />
                </Button>
              )}
              {!isDeleted && (
                <Button variant="ghost" size="icon-xs" title="删除" onClick={() => onDeletePortal(portal.name)}>
                  <XIcon className="size-3.5 text-destructive" />
                </Button>
              )}
            </div>
          )
        })}
        {pendingAdds.map((portal) => (
          <div key={portal.name} className="flex items-center gap-2 rounded border border-blue-300 bg-blue-50 px-2 py-1.5 dark:bg-blue-950/20">
            <div className="min-w-0 flex-1">
              <div className="text-xs font-medium truncate">{portal.name} (新增)</div>
              <div className="text-[10px] text-muted-foreground truncate">{portal.source_layer} → {portal.target_layer}</div>
            </div>
            <span className="text-[10px] text-blue-600 flex-shrink-0">待保存</span>
          </div>
        ))}
      </div>

      <h4 className="text-xs font-medium mb-2">添加传送门</h4>
      <div className="space-y-2 rounded border p-3">
        <Input placeholder="传送门名称" value={newPortal.name}
          onChange={(e) => onNewPortalChange({ ...newPortal, name: e.target.value })} className="h-7 text-xs" />
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] text-muted-foreground">源层</label>
            <Select value={newPortal.source_layer} onValueChange={(val) => onNewPortalChange({ ...newPortal, source_layer: val })}>
              <SelectTrigger size="sm" className="h-7 text-xs"><SelectValue /></SelectTrigger>
              <SelectContent>{layers.map((l) => (<SelectItem key={l.id} value={l.id}>{l.name}</SelectItem>))}</SelectContent>
            </Select>
          </div>
          <div>
            <label className="text-[10px] text-muted-foreground">源地点</label>
            <Input placeholder="可选" value={newPortal.source_location}
              onChange={(e) => onNewPortalChange({ ...newPortal, source_location: e.target.value })} className="h-7 text-xs" />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] text-muted-foreground">目标层</label>
            <Select value={newPortal.target_layer} onValueChange={(val) => onNewPortalChange({ ...newPortal, target_layer: val })}>
              <SelectTrigger size="sm" className="h-7 text-xs"><SelectValue placeholder="选择..." /></SelectTrigger>
              <SelectContent>{layers.map((l) => (<SelectItem key={l.id} value={l.id}>{l.name}</SelectItem>))}</SelectContent>
            </Select>
          </div>
          <div>
            <label className="text-[10px] text-muted-foreground">目标地点</label>
            <Input placeholder="可选" value={newPortal.target_location}
              onChange={(e) => onNewPortalChange({ ...newPortal, target_location: e.target.value })} className="h-7 text-xs" />
          </div>
        </div>
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-1.5 text-xs">
            <input type="checkbox" checked={newPortal.is_bidirectional}
              onChange={(e) => onNewPortalChange({ ...newPortal, is_bidirectional: e.target.checked })} className="rounded" />
            双向传送
          </label>
          <Button variant="outline" size="sm" onClick={onAddPortal}
            disabled={!newPortal.name || !newPortal.target_layer}>添加</Button>
        </div>
      </div>
    </div>
  )
}
