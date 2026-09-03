/** 关系图 / 地图 / 世界结构 / 层级 / 时间线 / 势力（自原 client.ts 拆分）。 */

import type {
  HierarchyRebuildResult,
  MapData,
  OverrideType,
  WorldStructureData,
  WorldStructureOverride,
} from "../types"
import { streamSse } from "../../../lib/api/client"
import { apiFetch, getBase, rangeParams } from "./_base"

export function fetchGraphData(
  novelId: string,
  start?: number,
  end?: number,
): Promise<Record<string, unknown>> {
  return apiFetch(`/novels/${novelId}/graph${rangeParams(start, end)}`)
}

export function fetchMapData(
  novelId: string,
  start?: number,
  end?: number,
  layerId?: string,
): Promise<MapData> {
  let params = rangeParams(start, end)
  if (layerId) {
    params += (params ? "&" : "?") + `layer_id=${encodeURIComponent(layerId)}`
  }
  return apiFetch<MapData>(`/novels/${novelId}/map${params}`)
}

export function fetchWorldStructure(
  novelId: string,
): Promise<WorldStructureData> {
  return apiFetch<WorldStructureData>(`/novels/${novelId}/world-structure`)
}

export function fetchWorldStructureOverrides(
  novelId: string,
): Promise<{ overrides: WorldStructureOverride[] }> {
  return apiFetch(`/novels/${novelId}/world-structure/overrides`)
}

export function saveWorldStructureOverrides(
  novelId: string,
  overrides: { override_type: OverrideType; override_key: string; override_json: Record<string, unknown> }[],
): Promise<WorldStructureData> {
  return apiFetch<WorldStructureData>(`/novels/${novelId}/world-structure/overrides`, {
    method: "PUT",
    body: JSON.stringify({ overrides }),
  })
}

export function deleteWorldStructureOverride(
  novelId: string,
  overrideId: number,
): Promise<WorldStructureData> {
  return apiFetch<WorldStructureData>(`/novels/${novelId}/world-structure/overrides/${overrideId}`, {
    method: "DELETE",
  })
}

export function rebuildHierarchy(
  novelId: string,
  onProgress?: (message: string) => void,
): Promise<HierarchyRebuildResult> {
  return (async () => {
    let done_received = false
    let result: HierarchyRebuildResult | null = null
    for await (const ev of streamSse(`/novels/${novelId}/world-structure/rebuild-hierarchy-v2`, {
      method: "POST",
      baseUrl: getBase(),
    })) {
      try {
        const data = JSON.parse(ev.data)
        if (data.stage === "done") {
          done_received = true
          result = data.result ?? { changes: [], summary: { total: 0 } }
        } else if (data.stage === "apply" || data.stage === "history") {
          done_received = true // v2 endpoint auto-applies
        } else if (data.stage === "error") {
          throw new Error(data.message)
        } else if (onProgress && data.message) {
          onProgress(data.message)
        }
      } catch (e) {
        if (e instanceof SyntaxError) continue /* skip parse errors */
        throw e
      }
    }
    if (!done_received) throw new Error("未收到重建结果")
    return (result ?? { changes: [], summary: { total: 0 } }) as unknown as HierarchyRebuildResult
  })()
}

export function applyHierarchyChanges(
  novelId: string,
  changes: { location: string; new_parent: string | null }[],
  locationTiers?: Record<string, string>,
): Promise<{
  status: string
  old_parent_count: number
  new_parent_count: number
  root_count: number
  roots: string[]
}> {
  return apiFetch(`/novels/${novelId}/world-structure/apply-hierarchy-changes`, {
    method: "POST",
    body: JSON.stringify({ changes, location_tiers: locationTiers }),
  })
}

export function spatialCompletion(
  novelId: string,
  onProgress?: (message: string) => void,
): Promise<{ relations_added: number; layer_changes: number }> {
  return (async () => {
    let result: { relations_added: number; layer_changes: number } | null = null
    for await (const ev of streamSse(`/novels/${novelId}/world-structure/spatial-completion`, {
      method: "POST",
      baseUrl: getBase(),
    })) {
      try {
        const data = JSON.parse(ev.data)
        if (data.stage === "done") {
          result = data.result ?? { relations_added: 0, layer_changes: 0 }
        } else if (data.stage === "error") {
          throw new Error(data.message)
        } else if (onProgress && data.message) {
          onProgress(data.message)
        }
      } catch (e) {
        if (e instanceof SyntaxError) continue /* skip parse errors */
        throw e
      }
    }
    if (!result) throw new Error("未收到补全结果")
    return result
  })()
}

export function saveLocationOverride(
  novelId: string,
  locationName: string,
  x: number,
  y: number,
  opts?: { constraint_type?: string; locked_parent?: string | null },
): Promise<{ status: string; message: string }> {
  return apiFetch(`/novels/${novelId}/map/layout/${encodeURIComponent(locationName)}`, {
    method: "PUT",
    body: JSON.stringify({ x, y, ...opts }),
  })
}

export function saveGeoLocationOverride(
  novelId: string,
  locationName: string,
  lat: number,
  lng: number,
  opts?: { constraint_type?: string; locked_parent?: string | null },
): Promise<{ status: string; message: string }> {
  return apiFetch(`/novels/${novelId}/map/layout/${encodeURIComponent(locationName)}`, {
    method: "PUT",
    body: JSON.stringify({ x: 0, y: 0, lat, lng, ...opts }),
  })
}

export function fetchTimelineData(
  novelId: string,
  start?: number,
  end?: number,
): Promise<Record<string, unknown>> {
  return apiFetch(`/novels/${novelId}/timeline${rangeParams(start, end)}`)
}

export function fetchFactionsData(
  novelId: string,
  start?: number,
  end?: number,
): Promise<Record<string, unknown>> {
  return apiFetch(`/novels/${novelId}/factions${rangeParams(start, end)}`)
}

// ── Foreshadowing ───────────────────────────────

export function fetchLocationSpatialSummary(
  novelId: string,
  name: string,
): Promise<{ source: string; target: string; relation_type: string; value: string; chapters: number[] }[]> {
  return apiFetch(`/novels/${novelId}/encyclopedia/${encodeURIComponent(name)}/spatial`)
}
