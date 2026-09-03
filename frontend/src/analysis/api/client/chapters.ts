/** 章节 / 搜索 / 书签 / 用户状态（自原 client.ts 拆分）。 */

import type {
  AnalysisChapter,
  ChapterContent,
  ChapterEntity,
  UserState,
} from "../types"
import { apiFetch } from "./_base"

export function fetchChapters(novelId: string): Promise<{ chapters: AnalysisChapter[] }> {
  return apiFetch(`/novels/${novelId}/chapters`)
}

export interface SearchResult {
  chapter_num: number
  title: string
  snippet: string
}

export function searchChapters(
  novelId: string,
  query: string,
): Promise<{ results: SearchResult[]; total: number }> {
  return apiFetch(`/novels/${novelId}/search?q=${encodeURIComponent(query)}`)
}

export function fetchChapterContent(
  novelId: string,
  chapterNum: number,
): Promise<ChapterContent> {
  return apiFetch(`/novels/${novelId}/chapters/${chapterNum}`)
}

export function excludeChapters(
  novelId: string,
  chapterNums: number[],
  excluded: boolean,
): Promise<{ chapters: AnalysisChapter[] }> {
  return apiFetch(`/novels/${novelId}/chapters/exclude`, {
    method: "PATCH",
    body: JSON.stringify({ chapter_nums: chapterNums, excluded }),
  })
}

export function fetchChapterEntities(
  novelId: string,
  chapterNum: number,
): Promise<{ entities: ChapterEntity[] }> {
  return apiFetch(`/novels/${novelId}/chapters/${chapterNum}/entities`)
}

export function fetchUserState(novelId: string): Promise<UserState> {
  return apiFetch(`/novels/${novelId}/user-state`)
}

export function saveUserState(
  novelId: string,
  state: { last_chapter: number; scroll_position?: number },
): Promise<{ ok: boolean }> {
  return apiFetch(`/novels/${novelId}/user-state`, {
    method: "PUT",
    body: JSON.stringify(state),
  })
}

// ── Bookmarks ─────────────────────────────────

export function fetchBookmarks(novelId: string): Promise<import("../types").Bookmark[]> {
  return apiFetch<{ bookmarks: import("../types").Bookmark[] }>(`/novels/${novelId}/bookmarks`)
    .then((r) => r.bookmarks)
}

export function addBookmark(
  novelId: string,
  chapterNum: number,
  scrollPosition: number,
  note?: string,
): Promise<import("../types").Bookmark> {
  return apiFetch(`/novels/${novelId}/bookmarks`, {
    method: "POST",
    body: JSON.stringify({ chapter_num: chapterNum, scroll_position: scrollPosition, note: note ?? "" }),
  })
}

export function deleteBookmark(bookmarkId: number): Promise<{ ok: boolean }> {
  return apiFetch(`/bookmarks/${bookmarkId}`, { method: "DELETE" })
}

// ── Novel Stats ─────────────────────────────────
