/** 关系图 / 地图 / 时间线 / 势力 / 地图图层覆盖（自原 client.ts 拆分）。
 *
 * 2026-09-19：随「层级重建链」归档，删掉了 7 个指向已删端点的函数
 * （rebuildHierarchy / spatialCompletion / fetchWorldStructure / overrides CRUD /
 * fetchLocationSpatialSummary）。地图三视图仍走 fetchMapData，不受影响。
 */

import type { MapData } from "../types"
import { apiFetch, rangeParams } from "./_base"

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

// saveLocationOverride / saveGeoLocationOverride（PUT /map/layout/*）随地图链
// 归档下线（2026-09-21）——它们只服务于地图拖拽编辑，端点已不存在。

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
