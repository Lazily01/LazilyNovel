import type { StyleProfile } from "./novels"
/** 总览 / 三级大纲 / 节拍（自原 client.ts 拆分）。 */

import { apiFetch } from "./_base"

export interface VolumeTechniques {
  爽点?: string[]
  钩子?: string
  情绪?: string
  伏笔?: string[]
}

export interface VolumeOverview {
  name: string
  range: string
  summary: string
  techniques?: VolumeTechniques
}

export interface OverviewReport {
  summary: string
  volumes: VolumeOverview[]
  skeleton: OutlineNode[]
  style: StyleProfile
}

export function fetchOverview(novelId: string): Promise<{ overview: OverviewReport; generated: boolean }> {
  return apiFetch(`/novels/${novelId}/outline/overview`)
}

export function extractOverview(novelId: string): Promise<{ overview: OverviewReport }> {
  return apiFetch(`/novels/${novelId}/outline/overview-extract`, { method: "POST" })
}

// ─── 四层大纲（L1总纲 / L2分卷 / L3节拍 / 漂移校验）──────────────────────

export interface OutlineNode {
  text: string
  description?: string
  children?: OutlineNode[]
}

export interface L1Outline {
  theme: string
  goal: string
  fear: string
  ending: string
  redlines: string[]
  conflict: string
}

export interface Beat {
  chapter: number
  title: string
  goal: string
  characters: string[]
  events: string
  emotion: string
  hook: string
  foreshadow: string
}

export function fetchL1(novelId: string): Promise<{ outline: L1Outline }> {
  return apiFetch(`/novels/${novelId}/outline/l1`)
}

export function putL1(novelId: string, body: L1Outline): Promise<{ ok: boolean }> {
  return apiFetch(`/novels/${novelId}/outline/l1`, { method: "PUT", body: JSON.stringify(body) })
}

export function fetchL2(novelId: string): Promise<{ outline: OutlineNode[]; generated: boolean }> {
  return apiFetch(`/novels/${novelId}/outline/l2`)
}

export function putL2(novelId: string, body: OutlineNode[]): Promise<{ ok: boolean }> {
  return apiFetch(`/novels/${novelId}/outline/l2`, { method: "PUT", body: JSON.stringify(body) })
}

/** 从事实层提取 L2 分卷大纲（拆书）。 */

export function extractL2(novelId: string): Promise<{ outline: OutlineNode[] }> {
  return apiFetch(`/novels/${novelId}/outline-extract`, { method: "POST" })
}

export function fetchL3(novelId: string): Promise<{ beats: Beat[] }> {
  return apiFetch(`/novels/${novelId}/outline/l3`)
}

export function putL3(novelId: string, body: Beat[]): Promise<{ ok: boolean }> {
  return apiFetch(`/novels/${novelId}/outline/l3`, { method: "PUT", body: JSON.stringify(body) })
}

/** 从 L2 拆解 L3 单章节拍。 */

export function generateL3(novelId: string): Promise<{ beats: Beat[] }> {
  return apiFetch(`/novels/${novelId}/outline/l3/generate`, { method: "POST" })
}

export function beatCheck(
  novelId: string,
  chapter: number,
): Promise<{ drifted: boolean; reason: string; beat: Beat | null }> {
  return apiFetch(`/novels/${novelId}/outline/beat-check?chapter=${chapter}`, { method: "POST" })
}

// 旧接口（兼容已发布页面，指向 L2）

export function fetchOutline(novelId: string): Promise<{ outline: OutlineNode[]; generated: boolean }> {
  return fetchL2(novelId)
}

export function extractOutline(novelId: string): Promise<{ outline: OutlineNode[] }> {
  return extractL2(novelId)
}

// ─── 文风 ─────────────────────────────────────────────
