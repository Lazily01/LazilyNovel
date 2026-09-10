/**
 * InlineLlmSetup — 内联 AI 引擎状态卡
 *
 * LLM 模型配置统一在主应用「AI 模型设置」（LLMEndpoint：文本 + embedding 端点）。
 * 这里只做两件事：
 * 1. 已配置 → 显示当前使用的模型，一键开始分析
 * 2. 未配置 → 引导去主应用「AI 模型设置」；同时展示本地 Ollama 环境状态
 *    （Ollama 可作为本地端点/向量来源，但配置入口仍在主应用设置）
 */

import { useEffect, useState } from "react"
import { HardDrive, Check, Loader2, ExternalLink, Settings2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { checkEnvironment } from "@/api/client"
import type { EnvironmentCheck } from "@/api/types"
import { useLlmInfoStore } from "@/stores/llmInfoStore"
import { toast } from "sonner"

interface InlineLlmSetupProps {
  onReady: () => void
  /** 跳转到主应用「AI 模型设置」的回调（由调用方注入导航） */
  onOpenMainSettings?: () => void
}

export function InlineLlmSetup({ onReady, onOpenMainSettings }: InlineLlmSetupProps) {
  const [env, setEnv] = useState<EnvironmentCheck | null>(null)
  const [checking, setChecking] = useState(false)

  useEffect(() => {
    checkEnvironment()
      .then(setEnv)
      .catch(() => {
        // 之前静默吞错：面板会一直显示为「未配置」，用户以为得去配，
        // 实际只是这次检测没成功。
        toast.error("AI 引擎环境检测失败")
      })
  }, [])

  const configured = Boolean(env?.endpoint_configured || env?.llm_model)
  const ollamaStatus = env?.ollama_status ?? "not_installed"

  return (
    <div className="rounded-xl border bg-card p-6">
      <h3 className="text-base font-semibold mb-1">AI 引擎</h3>

      {configured ? (
        // ── 已配置：只读展示当前模型 ──
        <div className="mt-3 space-y-3">
          <div className="rounded-md bg-green-500/10 p-3 text-sm text-green-700 dark:text-green-400 flex items-center gap-1.5">
            <Check className="h-4 w-4" />
            当前分析模型：{env?.llm_model ?? "未命名"}（来自主应用「AI 模型设置」）
          </div>
          {onOpenMainSettings && (
            <button
              onClick={onOpenMainSettings}
              className="text-xs text-muted-foreground hover:text-foreground inline-flex items-center gap-1"
            >
              <Settings2 className="h-3 w-3" /> 在「AI 模型设置」中更换模型
            </button>
          )}
          <Button onClick={onReady} className="w-full">
            开始分析
          </Button>
        </div>
      ) : (
        // ── 未配置：引导去主应用设置 ──
        <div className="mt-3 space-y-4">
          <p className="text-sm text-muted-foreground">
            分析小说需要 AI 模型。所有模型（云端 API / 本地）都统一在主应用
            <b>「AI 模型设置」</b>里配置，分析功能会直接使用你激活的端点。
          </p>

          {onOpenMainSettings ? (
            <Button onClick={onOpenMainSettings} className="w-full">
              <Settings2 className="mr-2 h-4 w-4" /> 打开「AI 模型设置」
            </Button>
          ) : (
            <div className="rounded-md bg-yellow-500/10 p-3 text-sm text-yellow-700 dark:text-yellow-400">
              请先到主应用「AI 模型设置」添加并激活一个文本端点，再回来开始分析。
            </div>
          )}

          {/* 本地 Ollama 环境状态（可作为本地端点/向量来源） */}
          <div className="rounded-lg bg-muted/50 p-4">
            <div className="flex items-center gap-2 mb-2">
              <HardDrive className="h-4 w-4 text-green-500" />
              <span className="text-sm font-medium">本地 Ollama 环境</span>
              <span
                className={`ml-auto inline-block h-2 w-2 rounded-full ${
                  ollamaStatus === "running"
                    ? "bg-green-500"
                    : ollamaStatus === "installed_not_running"
                      ? "bg-yellow-500"
                      : "bg-red-500"
                }`}
              />
            </div>
            <p className="text-xs text-muted-foreground">
              {ollamaStatus === "running"
                ? "Ollama 运行中，可在「AI 模型设置」里配置本地端点（http://localhost:11434/v1）。"
                : ollamaStatus === "installed_not_running"
                  ? "Ollama 已安装但未运行，请先启动 Ollama 应用。"
                  : (
                    <>
                      未安装 Ollama。访问{" "}
                      <a
                        href="https://ollama.com"
                        target="_blank"
                        rel="noopener"
                        className="text-primary hover:underline inline-flex items-center gap-0.5"
                      >
                        ollama.com <ExternalLink className="h-3 w-3" />
                      </a>{" "}
                      下载安装后运行 <code className="bg-muted rounded px-1 text-xs">ollama pull qwen3:8b</code>
                    </>
                  )}
            </p>
          </div>

          <Button
            variant="outline"
            disabled={checking}
            onClick={async () => {
              setChecking(true)
              try {
                const fresh = await checkEnvironment()
                setEnv(fresh)
                if (fresh.llm_model) {
                  useLlmInfoStore.getState().fetch(true)
                }
              } catch {
                // 之前无 catch：点「重新检测」失败后按钮转一圈就复原，无任何反馈。
                toast.error("检测失败，请稍后重试")
              } finally {
                setChecking(false)
              }
            }}
            className="w-full"
          >
            {checking ? <><Loader2 className="mr-2 h-4 w-4 animate-spin" /> 检测中...</> : "重新检测"}
          </Button>
        </div>
      )}
    </div>
  )
}
