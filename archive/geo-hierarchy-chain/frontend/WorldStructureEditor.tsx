import { useCallback, useEffect, useMemo, useState } from "react"
import {
  deleteWorldStructureOverride,
  fetchWorldStructure,
  fetchWorldStructureOverrides,
  saveWorldStructureOverrides,
} from "@/api/client"
import type {
  OverrideType,
  WorldStructureData,
  WorldStructureOverride,
  WorldStructurePortal,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"
import type { TabId } from "./worldStructureEditor/constants"
import LocationTreeTab from "./worldStructureEditor/LocationTreeTab"
import DetailPanel from "./worldStructureEditor/DetailPanel"
import PortalEditor from "./worldStructureEditor/PortalEditor"
import OverrideHistoryTab from "./worldStructureEditor/OverrideHistoryTab"
import XIcon from "./worldStructureEditor/icons"

// ── Main Component ──────────────────────────

interface WorldStructureEditorProps {
  novelId: string
  open: boolean
  onClose: () => void
  onStructureChanged: () => void
}

export function WorldStructureEditor({
  novelId,
  open,
  onClose,
  onStructureChanged,
}: WorldStructureEditorProps) {
  const [ws, setWs] = useState<WorldStructureData | null>(null)
  const [overrides, setOverrides] = useState<WorldStructureOverride[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<TabId>("tree")
  const [selectedLocation, setSelectedLocation] = useState<string | null>(null)
  const [search, setSearch] = useState("")

  // Pending changes: key = "type:locationName", value = override payload
  const [pendingChanges, setPendingChanges] = useState<
    Map<string, { type: OverrideType; key: string; json: Record<string, unknown> }>
  >(new Map())

  // Portal pending state (kept from original)
  const [pendingPortalAdds, setPendingPortalAdds] = useState<WorldStructurePortal[]>([])
  const [pendingPortalDeletes, setPendingPortalDeletes] = useState<Set<string>>(new Set())
  const [newPortal, setNewPortal] = useState({
    name: "",
    source_layer: "overworld",
    source_location: "",
    target_layer: "",
    target_location: "",
    is_bidirectional: true,
  })

  // Load data
  useEffect(() => {
    if (!open) return
    let cancelled = false
    setLoading(true)
    Promise.all([fetchWorldStructure(novelId), fetchWorldStructureOverrides(novelId)])
      .then(([wsData, ovData]) => {
        if (cancelled) return
        setWs(wsData)
        setOverrides(ovData.overrides)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [novelId, open])

  // Reset pending on data reload
  useEffect(() => {
    setPendingChanges(new Map())
    setPendingPortalAdds([])
    setPendingPortalDeletes(new Set())
    setSelectedLocation(null)
  }, [ws])

  const hasPendingChanges =
    pendingChanges.size > 0 || pendingPortalAdds.length > 0 || pendingPortalDeletes.size > 0

  // Overridden keys lookup
  const overriddenKeys = useMemo(() => {
    const set = new Set<string>()
    for (const ov of overrides) set.add(`${ov.override_type}:${ov.override_key}`)
    return set
  }, [overrides])

  // Save all pending changes
  const handleSave = useCallback(async () => {
    if (!hasPendingChanges) return
    setSaving(true)

    const batch: { override_type: OverrideType; override_key: string; override_json: Record<string, unknown> }[] = []

    for (const change of pendingChanges.values()) {
      batch.push({ override_type: change.type, override_key: change.key, override_json: change.json })
    }
    for (const portal of pendingPortalAdds) {
      batch.push({ override_type: "add_portal", override_key: portal.name, override_json: portal as unknown as Record<string, unknown> })
    }
    for (const portalName of pendingPortalDeletes) {
      batch.push({ override_type: "delete_portal", override_key: portalName, override_json: {} })
    }

    try {
      const updatedWs = await saveWorldStructureOverrides(novelId, batch)
      setWs(updatedWs)
      const ovData = await fetchWorldStructureOverrides(novelId)
      setOverrides(ovData.overrides)
      onStructureChanged()
      showToast("保存成功")
    } catch {
      showToast("保存失败")
    } finally {
      setSaving(false)
    }
  }, [hasPendingChanges, pendingChanges, pendingPortalAdds, pendingPortalDeletes, novelId, onStructureChanged])

  // Delete a specific override
  const handleDeleteOverride = useCallback(
    async (overrideId: number) => {
      try {
        const updatedWs = await deleteWorldStructureOverride(novelId, overrideId)
        setWs(updatedWs)
        setOverrides((prev) => prev.filter((o) => o.id !== overrideId))
        onStructureChanged()
        showToast("已重置为 AI 生成")
      } catch {
        showToast("删除失败")
      }
    },
    [novelId, onStructureChanged],
  )

  // Field change handler for detail panel
  const handleFieldChange = useCallback(
    (locName: string, field: "parent" | "region" | "layer" | "tier", value: string) => {
      const typeMap: Record<string, OverrideType> = {
        parent: "location_parent",
        region: "location_region",
        layer: "location_layer",
        tier: "location_tier",
      }
      const jsonMap: Record<string, Record<string, unknown>> = {
        parent: { parent: value },
        region: { region: value },
        layer: { layer_id: value },
        tier: { tier: value },
      }
      setPendingChanges((prev) => {
        const next = new Map(prev)
        next.set(`${field}:${locName}`, {
          type: typeMap[field],
          key: locName,
          json: jsonMap[field],
        })
        return next
      })
    },
    [],
  )

  const showToast = (msg: string) => {
    setToast(msg)
    setTimeout(() => setToast(null), 2500)
  }

  // Close on Escape
  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) { if (e.key === "Escape") onClose() }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, onClose])

  if (!open) return null

  return (
    <>
      {/* Backdrop */}
      <div className="fixed inset-0 z-40 bg-black/20" onClick={onClose} />

      {/* Drawer */}
      <div className={cn(
        "fixed top-0 right-0 z-50 flex h-screen flex-col border-l bg-background shadow-lg transition-all",
        selectedLocation ? "w-[820px]" : "w-[440px]",
      )}>
        {/* Header */}
        <div className="flex items-center justify-between border-b px-4 py-3">
          <h2 className="text-sm font-medium">编辑世界结构</h2>
          <div className="flex items-center gap-2">
            {hasPendingChanges && (
              <Button variant="default" size="sm" onClick={handleSave} disabled={saving}>
                {saving ? "保存中..." : `保存 (${pendingChanges.size + pendingPortalAdds.length + pendingPortalDeletes.size})`}
              </Button>
            )}
            <Button variant="ghost" size="icon-xs" onClick={onClose}>
              <XIcon className="size-4" />
            </Button>
          </div>
        </div>

        {/* Search */}
        <div className="px-4 py-2 border-b">
          <Input
            placeholder="搜索地点..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="h-7 text-xs"
          />
        </div>

        {/* Tabs */}
        <div className="flex border-b">
          {([
            ["tree", "地点层级"],
            ["portals", `传送门 (${ws?.portals?.length ?? 0})`],
            ["overrides", `覆盖记录 (${overrides.length})`],
          ] as [TabId, string][]).map(([id, label]) => (
            <button
              key={id}
              className={cn(
                "flex-1 px-3 py-2 text-xs font-medium transition-colors",
                activeTab === id
                  ? "border-b-2 border-primary text-primary"
                  : "text-muted-foreground hover:text-foreground",
              )}
              onClick={() => setActiveTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Content — dual-panel when location selected */}
        <div className={cn("flex flex-1 min-h-0", selectedLocation ? "flex-row" : "flex-col")}>
          {/* Left panel: tree / portals / overrides */}
          <div className={cn(
            "flex flex-col min-h-0 overflow-hidden",
            selectedLocation ? "w-[380px] border-r" : "flex-1",
          )}>
          {loading && (
            <div className="flex h-32 items-center justify-center">
              <p className="text-muted-foreground text-sm">加载中...</p>
            </div>
          )}

          {!loading && ws && activeTab === "tree" && (
            <LocationTreeTab
              ws={ws}
              search={search}
              selectedLocation={selectedLocation}
              overriddenKeys={overriddenKeys}
              pendingChanges={pendingChanges}
              onSelect={setSelectedLocation}
              onFieldChange={handleFieldChange}
              overrides={overrides}
              onDeleteOverride={handleDeleteOverride}
              hideDetail={!!selectedLocation}
            />
          )}

          {!loading && ws && activeTab === "portals" && (
            <PortalEditor
              portals={ws.portals}
              layers={ws.layers.map((l) => ({ id: l.layer_id, name: l.name }))}
              pendingAdds={pendingPortalAdds}
              pendingDeletes={pendingPortalDeletes}
              overriddenKeys={overriddenKeys}
              overrides={overrides}
              newPortal={newPortal}
              onNewPortalChange={setNewPortal}
              onAddPortal={() => {
                if (!newPortal.name || !newPortal.target_layer) return
                setPendingPortalAdds((prev) => [...prev, { ...newPortal, first_chapter: null }])
                setNewPortal({ name: "", source_layer: "overworld", source_location: "", target_layer: "", target_location: "", is_bidirectional: true })
              }}
              onDeletePortal={(name) => setPendingPortalDeletes((prev) => new Set([...prev, name]))}
              onDeleteOverride={handleDeleteOverride}
            />
          )}

          {!loading && ws && activeTab === "overrides" && (
            <OverrideHistoryTab overrides={overrides} onDelete={handleDeleteOverride} />
          )}
          </div>{/* end left panel */}

          {/* Right panel: detail card + edit (only when location selected) */}
          {selectedLocation && ws && (
            <div className="flex-1 flex flex-col min-h-0 overflow-y-auto">
              <DetailPanel
                locationName={selectedLocation}
                ws={ws}
                pendingChanges={pendingChanges}
                overrides={overrides}
                onFieldChange={handleFieldChange}
                onDeleteOverride={handleDeleteOverride}
                onClose={() => setSelectedLocation(null)}
                expanded
                novelId={novelId}
              />
            </div>
          )}
        </div>{/* end content flex-row */}

        {/* Toast */}
        {toast && (
          <div className="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-lg border bg-background px-3 py-2 text-xs shadow-lg">
            {toast}
          </div>
        )}
      </div>
    </>
  )
}

