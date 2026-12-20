import { useEffect, useMemo, useState } from "react"
import { fetchEntityProfile } from "@/api/client"
import type { LocationProfile } from "@/api/types"
import type { WorldStructureData, WorldStructureOverride } from "@/api/types"
import { LocationCard } from "@/components/entity-cards/LocationCard"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { cn } from "@/lib/utils"
import { TIER_OPTIONS } from "./constants"
import type { PendingChange, FieldName } from "./LocationTreeTab"
import SearchableField from "./SearchableField"
import XIcon from "./icons"
import { MapPin, Pencil, XCircle } from "lucide-react"

interface Props {
  locationName: string
  ws: WorldStructureData
  pendingChanges: Map<string, PendingChange>
  overrides: WorldStructureOverride[]
  onFieldChange: (locName: string, field: FieldName, value: string) => void
  onDeleteOverride: (id: number) => void
  onClose: () => void
  expanded?: boolean
  novelId?: string
}

export default function DetailPanel({
  locationName,
  ws,
  pendingChanges,
  overrides,
  onFieldChange,
  onDeleteOverride,
  onClose,
  expanded,
  novelId,
}: Props) {
  const currentParent =
    (pendingChanges.get(`parent:${locationName}`)?.json?.parent as string) ??
    ws.location_parents?.[locationName] ?? ""
  const currentRegion =
    (pendingChanges.get(`region:${locationName}`)?.json?.region as string) ??
    ws.location_region_map?.[locationName] ?? ""
  const currentLayer =
    (pendingChanges.get(`layer:${locationName}`)?.json?.layer_id as string) ??
    ws.location_layer_map?.[locationName] ?? "overworld"
  const currentTier =
    (pendingChanges.get(`tier:${locationName}`)?.json?.tier as string) ??
    ws.location_tiers?.[locationName] ?? ""

  const allLocationNames = useMemo(() => {
    const names = new Set([
      ...Object.keys(ws.location_parents ?? {}),
      ...Object.values(ws.location_parents ?? {}),
      ...Object.keys(ws.location_tiers ?? {}),
    ])
    names.delete(locationName) // can't be parent of self
    return [...names].sort()
  }, [ws, locationName])

  const allRegionNames = useMemo(() => {
    const regions = new Set<string>()
    for (const layer of ws.layers) {
      for (const r of layer.regions) regions.add(r.name)
    }
    return [...regions].sort()
  }, [ws.layers])

  const layerOptions = useMemo(
    () => ws.layers.map((l) => ({ value: l.layer_id, label: l.name })),
    [ws.layers],
  )

  // Check if any field has an override
  const relevantOverrides = overrides.filter(
    (ov) =>
      ov.override_key === locationName &&
      ["location_parent", "location_region", "location_layer", "location_tier"].includes(ov.override_type),
  )

  // Build parent chain for display
  const parentChain = useMemo(() => {
    const chain: string[] = []
    let cur = locationName
    const visited = new Set<string>()
    while (ws.location_parents?.[cur] && !visited.has(cur)) {
      visited.add(cur)
      cur = ws.location_parents[cur]
      chain.push(cur)
    }
    return chain.reverse()
  }, [ws.location_parents, locationName])

  // Load full location profile for expanded card
  const [locationProfile, setLocationProfile] = useState<LocationProfile | null>(null)
  useEffect(() => {
    if (!expanded || !locationName || !novelId) return
    let cancelled = false
    setLocationProfile(null)
    fetchEntityProfile(novelId, locationName, "location").then((data) => {
      if (!cancelled && data) setLocationProfile(data as unknown as LocationProfile)
    }).catch(() => {})
    return () => { cancelled = true }
  }, [expanded, locationName, novelId])

  return (
    <div className={cn(
      "bg-muted/20 space-y-2 flex-shrink-0",
      expanded ? "p-4" : "border-t p-3",
    )}>
      <div className="flex items-center justify-between">
        <h4 className={cn("font-medium truncate", expanded ? "text-base" : "text-sm")}>
          <MapPin className="mr-1 inline h-3.5 w-3.5" />{locationName}
        </h4>
        <Button variant="ghost" size="icon-xs" onClick={onClose}>
          <XIcon className="size-3.5" />
        </Button>
      </div>

      {/* Location full card (only in expanded mode) */}
      {expanded && (
        <div className="space-y-2">
          {/* Compact chain */}
          <div className="text-[10px] text-muted-foreground">
            {parentChain.length > 0 ? parentChain.join(" > ") + " > " : ""}<span className="text-foreground">{locationName}</span>
          </div>

          {/* Full LocationCard from API */}
          {locationProfile ? (
            <div className="border rounded-md p-2 max-h-[400px] overflow-y-auto">
              <LocationCard
                profile={locationProfile}
                onEntityClick={() => {}}
                novelId={novelId}
              />
            </div>
          ) : (
            <div className="text-xs text-muted-foreground py-4 text-center">加载地点信息...</div>
          )}

          <hr className="border-border" />
          <span className="text-[11px] font-medium text-foreground"><Pencil className="mr-1 inline h-3 w-3" />编辑</span>
        </div>
      )}

      <SearchableField
        label="父级"
        value={currentParent}
        options={allLocationNames}
        onChange={(v) => onFieldChange(locationName, "parent", v)}
        tierMap={ws.location_tiers}
        parentMap={ws.location_parents}
      />
      <SearchableField
        label="区域"
        value={currentRegion}
        options={allRegionNames}
        onChange={(v) => onFieldChange(locationName, "region", v)}
      />

      <div className="flex items-center gap-2">
        <span className="text-xs text-muted-foreground w-10 flex-shrink-0">层</span>
        <Select value={currentLayer} onValueChange={(v) => onFieldChange(locationName, "layer", v)}>
          <SelectTrigger size="sm" className="h-7 flex-1 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {layerOptions.map((l) => (
              <SelectItem key={l.value} value={l.value}>{l.label}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="flex items-center gap-2">
        <span className="text-xs text-muted-foreground w-10 flex-shrink-0">类型</span>
        <Select value={currentTier} onValueChange={(v) => onFieldChange(locationName, "tier", v)}>
          <SelectTrigger size="sm" className="h-7 flex-1 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {TIER_OPTIONS.map((t) => (
              <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Mark invalid button */}
      {currentTier !== "invalid" && (
        <Button
          variant="outline"
          size="xs"
          className="text-[10px] h-6 text-red-500 border-red-500/30 hover:bg-red-500/10"
          onClick={() => {
            onFieldChange(locationName, "tier", "invalid")
            onFieldChange(locationName, "parent", "")
          }}
        >
          <XCircle className="mr-1 h-3 w-3" />标记为无效地点
        </Button>
      )}
      {currentTier === "invalid" && (
        <div className="flex items-center gap-2 rounded bg-red-500/10 px-2 py-1">
          <span className="text-[10px] text-red-500">已标记为无效地点</span>
        </div>
      )}

      {relevantOverrides.length > 0 && (
        <div className="flex items-center gap-2 pt-1">
          <span className="text-[10px] text-amber-600">
            {relevantOverrides.length} 项已修改
          </span>
          {relevantOverrides.map((ov) => (
            <Button
              key={ov.id}
              variant="ghost"
              size="xs"
              className="text-[10px] h-5"
              onClick={() => onDeleteOverride(ov.id)}
            >
              重置 {ov.override_type.replace("location_", "")}
            </Button>
          ))}
        </div>
      )}
    </div>
  )
}
