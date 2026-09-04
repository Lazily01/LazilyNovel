/**
 * Anonymous local usage event tracker.
 * Events are stored in local SQLite only — never uploaded.
 * Respects the tracking_enabled setting.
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
