import type { MapData } from "../api/types"

/**
 * 地图装饰风格：写实 / 小尺度故事用纸面（不画噪声地形/假海岸线/排线领土），
 * 大尺度幻想世界保留地形氛围。
 *
 * 判定（依次）：
 * 1. geo_type === "realistic"（GeoResolver 真实地名命中）
 * 2. spatial_scale 为小尺度（房间/建筑/街区/城市——噪声地形在小尺度下是纯噪音）
 * 3. geo_type 缺失时按题材提示兜底（historical / urban）
 */
const SMALL_SCALES = new Set(["room", "building", "district", "city"])

export function mapDecor(data: MapData | null): "terrain" | "paper" {
  const ws = data?.world_structure
  if (ws?.geo_type === "realistic") return "paper"
  if (ws?.spatial_scale && SMALL_SCALES.has(ws.spatial_scale)) return "paper"
  if (!ws?.geo_type && (ws?.novel_genre_hint === "historical" || ws?.novel_genre_hint === "urban")) {
    return "paper"
  }
  return "terrain"
}
