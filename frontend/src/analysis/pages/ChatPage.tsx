import { useCallback, useEffect, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import Markdown from "react-markdown"
import { MessageCircle } from "lucide-react"
import { useChatStore } from "@/stores/chatStore"
import { novelPath } from "@/lib/novelPaths"
import { useLlmInfoStore, formatLlmLabel } from "@/stores/llmInfoStore"
import { EntityCardDrawer } from "@/components/entity-cards/EntityCardDrawer"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

export default function ChatPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const [input, setInput] = useState("")
  const [sidebarOpen, setSidebarOpen] = useState(true)

  const {
    conversations,
    activeConversationId,
    messages,
    streaming,
    streamingContent,
    loadConversations,
    newConversation,
    selectConversation,
    removeConversation,
    connectWs,
    disconnectWs,
    sendQuestion,
  } = useChatStore()

  const messagesEndRef = useRef<HTMLDivElement>(null)

  // LLM info for display
  const llmInfo = useLlmInfoStore()
  useEffect(() => { llmInfo.fetch() }, [])
  const llmLabel = formatLlmLabel(llmInfo.model, llmInfo.provider)

  // Load conversations
  useEffect(() => {
    if (!novelId) return
    loadConversations(novelId)
  }, [novelId, loadConversations])

  // Connect WebSocket
  useEffect(() => {
    if (!novelId) return
    connectWs(`fullpage-${novelId}`)
    return () => disconnectWs()
  }, [novelId, connectWs, disconnectWs])

  // Auto-scroll
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages, streamingContent])

  const handleSend = useCallback(async () => {
    if (!input.trim() || !novelId || streaming) return

    if (!activeConversationId) {
      await newConversation(novelId)
    }

    sendQuestion(novelId, input.trim())
    setInput("")
  }, [input, novelId, streaming, activeConversationId, newConversation, sendQuestion])

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault()
        handleSend()
      }
    },
    [handleSend],
  )

  function renderContent(text: string, role: "user" | "assistant") {
    if (role === "user") {
      return <p className="whitespace-pre-wrap">{text}</p>
    }
    return <div className="prose prose-sm dark:prose-invert max-w-none break-words"><Markdown>{text}</Markdown></div>
  }

  return (
    <div className="flex h-full flex-col">
      {/* 页头：eyebrow + 衬线标题（warm-editorial） */}
      <div className="shrink-0 border-b border-stone-100 px-5 py-3.5 flex items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-600">
            工具 · 问答
          </div>
          <h1 className="font-display mt-0.5 text-lg font-bold text-stone-900">设定问答</h1>
        </div>
        <span className="text-[10px] text-stone-400">
          Cmd/Ctrl+K 快速问答
        </span>
      </div>

      <div className="flex min-h-0 flex-1">
        {/* Sidebar: conversation list */}
        {sidebarOpen && (
          <div className="flex w-60 flex-shrink-0 flex-col border-r border-stone-100">
            <div className="px-3 py-2.5">
              <Button
                variant="outline"
                size="xs"
                className="w-full rounded-lg border-stone-200 hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-700 transition"
                onClick={() => novelId && newConversation(novelId)}
              >
                + 新建对话
              </Button>
            </div>

            <div className="flex-1 overflow-auto">
              {conversations.map((conv) => {
                const active = activeConversationId === conv.id
                return (
                  <div
                    key={conv.id}
                    className={cn(
                      "group relative flex cursor-pointer items-center gap-2 px-4 py-2 text-sm transition-colors",
                      active
                        ? "bg-emerald-50/70 font-medium text-emerald-900"
                        : "text-stone-600 hover:bg-emerald-50/40 hover:text-stone-900",
                    )}
                    onClick={() => selectConversation(conv.id)}
                  >
                    {active && (
                      <span className="absolute inset-y-1 left-0 w-[3px] rounded-full bg-[var(--c-brand)]" />
                    )}
                    <span className="flex-1 truncate">{conv.title}</span>
                    <span className="text-[10px] text-stone-400 tabular-nums">
                      {conv.message_count ?? 0}
                    </span>
                    <button
                      className="text-xs text-stone-400 opacity-0 transition hover:text-red-500 group-hover:opacity-100"
                      onClick={(e) => {
                        e.stopPropagation()
                        removeConversation(conv.id)
                      }}
                      aria-label="删除对话"
                    >
                      ✕
                    </button>
                  </div>
                )
              })}

              {conversations.length === 0 && (
                <p className="py-4 text-center text-xs text-stone-400">
                  暂无对话
                </p>
              )}
            </div>
          </div>
        )}

        {/* Main chat area */}
        <div className="flex min-w-0 flex-1 flex-col">
          {/* 会话条 */}
          <div className="flex flex-shrink-0 items-center gap-3 border-b border-stone-100 px-4 py-2">
            <button
              className="text-sm text-stone-400 hover:text-stone-700 transition"
              onClick={() => setSidebarOpen(!sidebarOpen)}
              title={sidebarOpen ? "收起对话列表" : "展开对话列表"}
            >
              {sidebarOpen ? "◁" : "▷"}
            </button>
            {activeConversationId && (
              <span className="truncate text-xs text-stone-500">
                {conversations.find((c) => c.id === activeConversationId)?.title}
              </span>
            )}
            <div className="flex-1" />
            <span className="flex items-center gap-1 text-[10px] text-stone-400">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              {llmLabel || "AI 引擎"}
            </span>
          </div>

          {/* Messages */}
          <div className="min-h-0 flex-1 space-y-4 overflow-auto px-6 py-4">
            {messages.length === 0 && !streaming && (
              <div className="flex h-full flex-col items-center justify-center gap-3 text-stone-400">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50">
                  <MessageCircle size={20} className="text-emerald-500" />
                </div>
                <p className="font-display text-base font-bold text-stone-700">向你的小说提问</p>
                <p className="text-xs text-stone-400">基于已分析的章节内容回答</p>
                <div className="mt-3 flex max-w-md flex-wrap justify-center gap-2">
                  {[
                    "主角是谁？有什么能力？",
                    "主要角色之间的关系是什么？",
                    "故事发生在什么地方？",
                    "目前剧情发展到了什么阶段？",
                  ].map((q) => (
                    <button
                      key={q}
                      className="rounded-full border border-stone-200 px-3 py-1.5 text-xs text-stone-500 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-700"
                      onClick={() => setInput(q)}
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                className={cn(
                  "max-w-[75%]",
                  msg.role === "user" ? "ml-auto" : "mr-auto",
                )}
              >
                <div className="flex items-start gap-2">
                  {msg.role === "assistant" && (
                    <div className="mt-0.5 flex size-7 flex-shrink-0 items-center justify-center rounded-full bg-emerald-100">
                      <span className="text-xs font-bold text-emerald-700">AI</span>
                    </div>
                  )}
                  <div
                    className={cn(
                      "rounded-xl px-4 py-2.5",
                      msg.role === "user"
                        ? "bg-emerald-500 text-white"
                        : "bg-stone-100 text-stone-800",
                    )}
                  >
                    {renderContent(msg.content, msg.role)}
                  </div>
                </div>

                {msg.role === "assistant" && msg.sources.length > 0 && (
                  <div className="ml-9 mt-1 flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] text-stone-400">来源:</span>
                    {msg.sources.map((ch) => (
                      <button
                        key={ch}
                        className="rounded-full border border-stone-200 px-2 py-0.5 text-[10px] text-stone-500 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-700"
                        onClick={() => navigate(novelPath(novelId!, "read", `chapter=${ch}`))}
                      >
                        第{ch}章
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}

            {/* Streaming */}
            {streaming && streamingContent && (
              <div className="mr-auto max-w-[75%]">
                <div className="flex items-start gap-2">
                  <div className="mt-0.5 flex size-7 flex-shrink-0 items-center justify-center rounded-full bg-emerald-100">
                    <span className="text-xs font-bold text-emerald-700">AI</span>
                  </div>
                  <div className="rounded-xl bg-stone-100 px-4 py-2.5 text-stone-800">
                    <div className="prose prose-sm dark:prose-invert max-w-none break-words"><Markdown>{streamingContent}</Markdown></div>
                    <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-stone-400/50" />
                  </div>
                </div>
              </div>
            )}

            {streaming && !streamingContent && (
              <div className="mr-auto max-w-[75%]">
                <div className="flex items-start gap-2">
                  <div className="mt-0.5 flex size-7 flex-shrink-0 items-center justify-center rounded-full bg-emerald-100">
                    <span className="text-xs font-bold text-emerald-700">AI</span>
                  </div>
                  <div className="rounded-xl bg-stone-100 px-4 py-2.5">
                    <span className="animate-pulse text-sm text-stone-400">
                      {llmLabel ? `${llmLabel} 思考中...` : "正在思考..."}
                    </span>
                  </div>
                </div>
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>

          {/* Input */}
          <div className="flex-shrink-0 border-t border-stone-100 px-6 py-3">
            <div className="mx-auto flex max-w-3xl gap-3">
              <textarea
                className="flex-1 resize-none rounded-xl border border-stone-200 bg-[var(--c-surface)] px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-200"
                rows={2}
                placeholder="输入问题... (Enter 发送, Shift+Enter 换行)"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={streaming}
              />
              <Button
                className="self-end"
                size="sm"
                onClick={handleSend}
                disabled={!input.trim() || streaming}
              >
                发送
              </Button>
            </div>
          </div>
        </div>

        {novelId && <EntityCardDrawer novelId={novelId} />}
      </div>
    </div>
  )
}
