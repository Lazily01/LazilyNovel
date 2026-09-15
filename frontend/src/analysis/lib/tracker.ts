/**
 * Anonymous local usage event tracker.
 * Events are stored in local SQLite only — never uploaded.
 *
 * 关于 tracking_enabled 开关（2026-09-15 更正）：
 * 这个开关**是存在的**，由后端强制：`/api/analysis/usage/track` 会先查
 * `app_settings.tracking_enabled`（默认 true），为 false 时直接返回
 * `{ok: false, reason: "tracking_disabled"}` 且不落库；配套还有
 * GET/PUT `/api/analysis/usage/tracking-enabled`。
 * 因此前端**不需要**自己判断这个开关 —— 只管发，后端会拦。
 * （此前本文件的注释断言「前后端都没有这个开关」，与后端实现相反，已改正。）
 *
 * 埋点端点挂在 /api/analysis/usage/track（与 client.ts 的 getBase() 一致）。
 */

const TRACK_URL = `${import.meta.env.VITE_API_BASE ?? "/api/analysis"}/usage/track`

export type EventType =
  | "novel_delete"
  | "analysis_start"
  | "analysis_complete"
  | "view_entity_card"
  | "view_graph"
  | "view_map"
  | "view_timeline"
  | "view_factions"
  | "view_encyclopedia"
  | "view_foreshadowing"
  | "view_conflicts"
  | "conflict_jump_text"
  | "conflict_ai_fix"
  | "view_screenplay"
  | "chat_question"
  | "prescan_start"

export function trackEvent(eventType: EventType, metadata?: Record<string, unknown>): void {
  // Fire and forget — never block the UI
  fetch(TRACK_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ event_type: eventType, metadata: metadata ?? {} }),
  }).catch(() => {
    // Silently ignore tracking failures
  })
}
