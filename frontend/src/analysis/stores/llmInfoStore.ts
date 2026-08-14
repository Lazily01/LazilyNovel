import { create } from "zustand"
import { checkEnvironment } from "@/api/client"

interface LlmInfoState {
  model: string | null
  provider: string | null // "openai" | "anthropic" | "none"（主应用激活端点协议）
  loading: boolean
  /** Fetch LLM info from backend health-check. Cached — only fetches once per session unless force=true. */
  fetch: (force?: boolean) => Promise<void>
}

export const useLlmInfoStore = create<LlmInfoState>((set, get) => ({
  model: null,
  provider: null,
  loading: false,

  fetch: async (force = false) => {
    const s = get()
    if (!force && s.model) return
    if (s.loading) return
    set({ loading: true })
    try {
      const env = await checkEnvironment()
      set({
        model: env.llm_model || null,
        provider: env.llm_provider || null,
        loading: false,
      })
    } catch {
      set({ loading: false })
    }
  },
}))

/** Format model label for display: "deepseek-chat（云端）" / "claude-*（Claude）" / 无端点时仅模型名 */
export function formatLlmLabel(
  model: string | null | undefined,
  provider: string | null | undefined,
): string {
  if (!model) return ""
  if (!provider || provider === "none") return model
  const suffix = provider === "anthropic" ? "Claude" : "云端"
  return `${model}（${suffix}）`
}
