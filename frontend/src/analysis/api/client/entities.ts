/** 实体档案 / 别名归并拆分 / 概念勘误（自原 client.ts 拆分）。 */

import type {
  EntitySummary,
  EntityOverride,
} from "../types"
import { apiFetch } from "./_base"

export interface PersonSummary {
  name: string
  role: "main" | "major" | "minor"
  chapter_count: number
  first_chapter: number
  last_chapter: number
  relation_count: number
  foreshadow_count: number
  description: string
  aliases: string[]
}

export function fetchPersons(
  novelId: string,
  chapterStart?: number,
  chapterEnd?: number,
): Promise<{ persons: PersonSummary[]; total_chapters: number }> {
  const params: string[] = []
  if (chapterStart) params.push(`chapter_start=${chapterStart}`)
  if (chapterEnd) params.push(`chapter_end=${chapterEnd}`)
  const qs = params.length > 0 ? `?${params.join("&")}` : ""
  return apiFetch<{ persons: PersonSummary[]; total_chapters: number }>(`/novels/${novelId}/entities/persons${qs}`)
}

export function fetchEntities(
  novelId: string,
  type?: string,
): Promise<{ entities: EntitySummary[]; alias_map: Record<string, string> }> {
  const params = type ? `?type=${type}` : ""
  return apiFetch(`/novels/${novelId}/entities${params}`)
}

export function fetchEntityProfile(
  novelId: string,
  name: string,
  type?: string,
): Promise<Record<string, unknown>> {
  const params = type ? `?type=${type}` : ""
  return apiFetch(`/novels/${novelId}/entities/${encodeURIComponent(name)}${params}`)
}

// ── Entity alias overrides (manual merge/split) ──────

/** POST/DELETE that surfaces the backend's Chinese error message on failure. */

export function listEntityOverrides(novelId: string): Promise<{ overrides: EntityOverride[] }> {
  return apiFetch(`/novels/${novelId}/entity-overrides`)
}

export function mergeAliases(
  novelId: string,
  members: string[],
  canonical: string,
): Promise<{ status: string; override_id: number }> {
  return apiFetch(`/novels/${novelId}/entity-overrides/merge`, {
    method: "POST",
    body: JSON.stringify({ members, canonical }),
  })
}

export function splitAliases(
  novelId: string,
  source: string,
  aliases: string[],
  to: string | null,
): Promise<{ status: string; override_id: number }> {
  return apiFetch(`/novels/${novelId}/entity-overrides/split`, {
    method: "POST",
    body: JSON.stringify({ source, aliases, to }),
  })
}

export function renameEntity(
  novelId: string,
  source: string,
  to: string,
): Promise<{ status: string; override_id: number }> {
  return apiFetch(`/novels/${novelId}/entity-overrides/rename`, {
    method: "POST",
    body: JSON.stringify({ source, to }),
  })
}

export function conceptRename(novelId: string, name: string, to: string) {
  return apiFetch<{ status: string; override_id: number }>(
    `/novels/${novelId}/entity-overrides/concept-rename`,
    { method: "POST", body: JSON.stringify({ name, to }) },
  )
}

export function conceptRecategory(novelId: string, name: string, to: string) {
  return apiFetch<{ status: string; override_id: number }>(
    `/novels/${novelId}/entity-overrides/concept-recategory`,
    { method: "POST", body: JSON.stringify({ name, to }) },
  )
}

export function conceptDelete(novelId: string, name: string) {
  return apiFetch<{ status: string; override_id: number }>(
    `/novels/${novelId}/entity-overrides/concept-delete`,
    { method: "POST", body: JSON.stringify({ name }) },
  )
}

export function deleteEntityOverride(
  novelId: string,
  overrideId: number,
): Promise<{ status: string }> {
  return apiFetch(`/novels/${novelId}/entity-overrides/${overrideId}`, {
    method: "DELETE",
  })
}

// ── Visualization ────────────────────────────────
