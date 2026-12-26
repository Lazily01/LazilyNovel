/** 百科统计 / 条目 / 概念详情 / 地点冲突（自原 client.ts 拆分）。 */

import { apiFetch } from "./_base"

export function fetchEncyclopediaStats(
  novelId: string,
): Promise<Record<string, unknown>> {
  return apiFetch(`/novels/${novelId}/encyclopedia`)
}

export function fetchEncyclopediaEntries(
  novelId: string,
  category?: string,
  sort?: string,
  chapterStart?: number,
  chapterEnd?: number,
): Promise<{ entries: { name: string; type: string; category: string; definition: string; first_chapter: number; last_chapter?: number; tier?: string; parent?: string | null; depth?: number; chapter_count?: number }[] }> {
  const params: string[] = []
  // 分类名来自后端对 LLM 抽取结果的归类（自由中文文本），可能含 & / # / +。
  // 不编码时 & 会裂成两个查询参数、# 会截断 URL —— 两者都是静默返回错误结果。
  if (category) params.push(`category=${encodeURIComponent(category)}`)
  if (sort) params.push(`sort=${encodeURIComponent(sort)}`)
  if (chapterStart) params.push(`chapter_start=${chapterStart}`)
  if (chapterEnd) params.push(`chapter_end=${chapterEnd}`)
  const qs = params.length > 0 ? `?${params.join("&")}` : ""
  return apiFetch(`/novels/${novelId}/encyclopedia/entries${qs}`)
}

export function fetchConceptDetail(
  novelId: string,
  name: string,
): Promise<Record<string, unknown>> {
  return apiFetch(`/novels/${novelId}/encyclopedia/${encodeURIComponent(name)}`)
}

export function fetchLocationConflicts(
  novelId: string,
): Promise<Record<string, { type: string; severity: string; description: string; chapters: number[] }[]>> {
  return apiFetch(`/novels/${novelId}/encyclopedia/location-conflicts`)
}

// ─── 总概（拆解报告：论述/技法/骨架/文风）──────────────────────────────
