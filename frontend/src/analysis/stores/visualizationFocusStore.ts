/**
 * Cross-module focus state for Map ↔ Timeline ↔ Reading linking.
 *
 * Pattern: same as entityCardStore — globally accessible, action-based.
 * Any page can set focus; any page can consume and react.
 */
import { create } from "zustand"

interface VisualizationFocusState {
  /** Location to highlight/fly-to on Map */
  focusLocation: string | null
  /** AnalysisChapter to scroll-to on Timeline */
  focusChapter: number | null
  /** Person to locate on the graph or use as the timeline filter */
  focusPerson: string | null
  /** Source page that triggered the focus (prevents feedback loops) */
  source: "map" | "timeline" | "reading" | "person" | null

  setFocusLocation: (name: string | null, source?: "map" | "timeline" | "reading" | "person" | null) => void
  setFocusChapter: (chapter: number | null, source?: "map" | "timeline" | "reading" | "person" | null) => void
  setFocusPerson: (name: string | null, source?: "map" | "timeline" | "reading" | "person" | null) => void
  clear: () => void
}

export const useVisualizationFocusStore = create<VisualizationFocusState>((set) => ({
  focusLocation: null,
  focusChapter: null,
  focusPerson: null,
  source: null,

  setFocusLocation: (name, source = null) =>
    set({ focusLocation: name, source }),

  setFocusChapter: (chapter, source = null) =>
    set({ focusChapter: chapter, source }),

  setFocusPerson: (name, source = null) =>
    set({ focusPerson: name, source }),

  clear: () =>
    set({ focusLocation: null, focusChapter: null, focusPerson: null, source: null }),
}))
