/** analysis API 共用底座：baseUrl 解析 + request 薄封装。

从原 client.ts 拆出（统一函数层组织，与 lib/api/ 风格对齐）。
各域文件在 client/ 下；对外入口是 index.ts（import 路径保持不变）。
 */
import { request } from "../../../lib/api/client"
import { isTauri, getSidecarBaseUrl } from "../sidecarBridge"

export function getBase(): string {
  if (isTauri) return `${getSidecarBaseUrl()}/api`
  // 作品分析引擎已并入主应用 API：VITE_API_BASE=/api/analysis（build 时注入）
  const sub = (import.meta.env.VITE_API_BASE as string) || "/api/analysis"
  return sub
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const { headers, body, method, signal } = init ?? {}
  return request<T>(path, {
    method: (method as "GET" | "POST" | "PUT" | "DELETE" | "PATCH") ?? "GET",
    headers: headers as Record<string, string>,
    body: typeof body === "string" ? body : body ? JSON.stringify(body) : undefined,
    signal: signal ?? undefined,
    baseUrl: getBase(),
    timeoutMs: 120_000,
  })
}

export function rangeParams(start?: number, end?: number): string {
  const parts: string[] = []
  if (start != null) parts.push(`chapter_start=${start}`)
  if (end != null) parts.push(`chapter_end=${end}`)
  return parts.length > 0 ? `?${parts.join("&")}` : ""
}
