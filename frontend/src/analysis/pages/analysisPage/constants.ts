/** AnalysisPage 共享常量与格式化工具。 */

export const TYPE_LABELS: Record<string, string> = {
  person: "人物", location: "地点", item: "物品",
  org: "组织", concept: "概念", unknown: "未知",
}
export const TYPE_BADGE_COLORS: Record<string, string> = {
  person: "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300",
  location: "bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300",
  item: "bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-300",
  org: "bg-purple-100 text-purple-700 dark:bg-purple-900/40 dark:text-purple-300",
  concept: "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300",
  unknown: "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400",
}

export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(0)}K`
  return String(n)
}

export function formatDuration(ms: number): string {
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s}秒`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}分${s % 60}秒`
  const h = Math.floor(m / 60)
  return `${h}小时${m % 60}分`
}
