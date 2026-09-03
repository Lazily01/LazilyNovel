/** 环境体检 / ollama / 预算 / 模型基准（自原 client.ts 拆分）。 */

import type {
  EnvironmentCheck,
} from "../types"
import { streamSse } from "../../../lib/api/client"
import { apiFetch, getBase } from "./_base"

export function checkEnvironment(): Promise<EnvironmentCheck> {
  return apiFetch<EnvironmentCheck>("/settings/health-check")
}

export function startOllama(): Promise<{ success: boolean; error?: string }> {
  return apiFetch<{ success: boolean; error?: string }>("/settings/ollama/start", {
    method: "POST",
  })
}

export function fetchHardware(): Promise<import("../types").HardwareInfo> {
  return apiFetch<import("../types").HardwareInfo>("/settings/hardware")
}

export function fetchModelRecommendations(): Promise<{
  total_ram_gb: number
  recommendations: import("../types").ModelRecommendation[]
}> {
  return apiFetch("/settings/ollama/recommendations")
}

export function pullOllamaModel(
  model: string,
  onProgress: (data: { status: string; completed?: number; total?: number; error?: string }) => void,
  onDone: () => void,
  onError: (error: string) => void,
): () => void {
  const controller = new AbortController()
  ;(async () => {
    for await (const ev of streamSse("/settings/ollama/pull", {
      method: "POST",
      body: { model },
      signal: controller.signal,
      baseUrl: getBase(),
    })) {
      try {
        const data = JSON.parse(ev.data)
        onProgress(data)
        if (data.status === "success") {
          onDone()
          return
        }
        if (data.status === "error") {
          onError(data.error ?? "未知错误")
          return
        }
      } catch { /* skip parse errors */ }
    }
    onDone()
  })().catch((err) => {
    if (err.name !== "AbortError") onError(err.message)
  })
  return () => controller.abort()
}

export function fetchSettings(): Promise<{
  settings: {
    llm_provider: string
    llm_model: string | null
    embedding_model: string | null
    context_window: number
    llm_quality_review: boolean
  }
}> {
  return apiFetch("/settings")
}

export function fetchRunningTasks(): Promise<{ running_count: number }> {
  return apiFetch("/settings/running-tasks")
}

export function runModelBenchmark(): Promise<import("../types").BenchmarkResult> {
  return apiFetch("/settings/model-benchmark", { method: "POST" })
}

export function fetchBenchmarkHistory(): Promise<import("../types").BenchmarkRecord[]> {
  return apiFetch("/settings/model-benchmark/history")
}

export function deleteBenchmarkRecord(id: number): Promise<{ success: boolean }> {
  return apiFetch(`/settings/model-benchmark/history/${id}`, { method: "DELETE" })
}

export function fetchBudget(): Promise<import("../types").BudgetInfo> {
  return apiFetch("/settings/budget")
}

export function setBudget(monthlyCny: number): Promise<{ success: boolean; monthly_budget_cny: number }> {
  return apiFetch("/settings/budget", {
    method: "POST",
    body: JSON.stringify({ monthly_budget_cny: monthlyCny }),
  })
}

// ── Chapters & Reading ───────────────────────────
