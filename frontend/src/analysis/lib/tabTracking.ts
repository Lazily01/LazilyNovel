import { LS_KEYS, lsGetJSON, lsSetJSON } from '../../lib/persist'

/** Track that a visualization tab has been visited */
export function recordTabVisit(tabName: string) {
  const existing = lsGetJSON<string[]>(LS_KEYS.analysisTabsVisited) ?? []
  const updated = Array.from(new Set([...existing, tabName]))
  lsSetJSON(LS_KEYS.analysisTabsVisited, updated)
}

/** Check if user has visited >= N distinct tabs */
export function hasVisitedTabs(minCount: number): boolean {
  const tabs = lsGetJSON<string[]>(LS_KEYS.analysisTabsVisited)
  return (tabs?.length ?? 0) >= minCount
}
