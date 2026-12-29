/**
 * 对话发送核心逻辑：SSE 流式接收、工具过程、写入撤销、兜底保存。
 * 从 AssistantChatPanel 拆出：主组件保留渲染与对话列表状态，
 * 本 hook 拥有「一轮发送」相关的全部状态与副作用。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  createConversation,
  getConversation,
  getLatestConversationTurn,
  listConversations,
  startConversationTurn,
  stopConversationTurn,
  streamConversationTurn,
  streamConversationTurnLive,
  isActiveConversationTurn,
  type ConversationMessage,
  type ConversationSummary,
  type ConversationTurn,
} from '../../../lib/api/conversations';
import {
  createNextChapter,
  deleteChapter,
  getChapter,
  listChapterRevisions,
  listChapters,
  restoreChapterRevision,
  saveChapterContent,
} from '../../../lib/api/chapters';
import { errorMessage } from '../../../lib/errors';
import { getVersion, observeVersion } from '../contentVersions';
import { useAssistantStore } from '../assistantStore';
import type { AiWriteInfo, ChatArtifact, ChatQuote, ToolStep } from './types';
import { looksLikeProseDraft, stripMarkdownHeadings, textToHtml } from './utils';
import { createSmoothStreamRevealer, type SmoothStreamRevealer } from './smoothStream';
import { dedupeRepeatedQuestion } from './MessageBubble';

interface UseChatSendOptions {
  getEndpointId?: () => number | undefined;
  storyId: number;
  getChapterContent?: () => string;
  currentChapterId?: number | null;
  currentChapterNumber?: number | null;
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  onChaptersChanged?: (info?: AiWriteInfo) => void;
  setMessages: React.Dispatch<React.SetStateAction<ConversationMessage[]>>;
  setConversations: React.Dispatch<React.SetStateAction<ConversationSummary[]>>;
  setActiveConvId: React.Dispatch<React.SetStateAction<number | null>>;
  /** 读取当前活动会话（send 时点调用，避免闭包过期） */
  getActiveConvId: () => number | null;
  /** 读取当前引用（send 时点调用，避免闭包过期） */
  getQuote: () => ChatQuote | null;
  /** 引用已随消息发出，通知主组件清空 */
  onQuoteSent: () => void;
  /** 服务端已接收消息，可清空本次发送的输入草稿。 */
  onMessageAccepted?: (content: string) => void;
}

export interface UseChatSendResult {
  sending: boolean;
  /** 工具执行进度文案（流式气泡内展示） */
  toolStatus: string;
  toolSteps: ToolStep[];
  /** 本轮产出的工件（章节/报告/草稿），下一轮发送时清空 */
  artifacts: ChatArtifact[];
  /** true 表示这一轮已完整结束；离页/停止/失败不得触发自动重试。 */
  send: (override?: string) => Promise<boolean>;
  resume: (conversationId: number, messages: ConversationMessage[]) => Promise<void>;
  stop: () => void;
  /** 故事切换时调用：作废进行中的请求并中断流 */
  reset: () => void;
  /** 关闭草稿工件（仅当作草稿，不落库） */
  dismissDraft: (id: number) => void;
  handleUndoWrite: () => Promise<void>;
  handleSaveNew: (artifactId: number) => Promise<void>;
  handleAppendToCurrent: (artifactId: number) => Promise<void>;
  handleWriteToChapter: (artifactId: number) => Promise<void>;
}

function draftKey(chapterNumber: number | undefined, text: string): string {
  return `${chapterNumber ?? 'none'}:${text.length}:${text.slice(0, 40)}`;
}

/** 剧本节拍（场次/△动作/台词）每行独立成 <p>，不能像小说散文那样按空行并段。 */
export function draftBodyToHtml(text: string, unit: string): string {
  const clean = stripMarkdownHeadings(text);
  if (unit !== '集') return textToHtml(clean);
  const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const lines = clean.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  return lines.length ? lines.map((l) => `<p>${esc(l)}</p>`).join('') : '<p></p>';
}

export function useChatSend(opts: UseChatSendOptions): UseChatSendResult {
  const {
    storyId,
    getChapterContent,
    currentChapterId,
    currentChapterNumber,
    onWriteStart,
    onWriteDelta,
    onWriteEnd,
    onChaptersChanged,
    setMessages,
    setConversations,
    setActiveConvId,
    getActiveConvId,
    getQuote,
    onQuoteSent,
    onMessageAccepted,
    getEndpointId,
  } = opts;
  const unit = useAssistantStore.getState().session.storyId === storyId && useAssistantStore.getState().session.isScript
    ? '集' : '章';

  const [sending, setSending] = useState(false);
  const [toolStatus, setToolStatus] = useState('');
  const [toolSteps, setToolSteps] = useState<ToolStep[]>([]);
  const [artifacts, setArtifacts] = useState<ChatArtifact[]>([]);
  // 已被采纳写入/追加/丢弃过的草稿指纹：刷新或 resume 重新扫描 tool_events 时不再冒回来
  const settledDraftsRef = useRef<Set<string>>(new Set());
  const retainToolDrafts = useCallback((tools: ConversationTurn['tool_events']) => {
    for (const tool of tools) {
      const draft = tool.draft;
      if (!draft?.text.trim()) continue;
      if (settledDraftsRef.current.has(draftKey(draft.chapter_number, draft.text))) continue;
      setArtifacts((prev) => prev.some((artifact) => artifact.kind === 'draft'
        && artifact.targetChapterNumber === draft.chapter_number && artifact.text === draft.text)
        ? prev : [...prev, { id: Date.now() + Math.random(), kind: 'draft', text: draft.text, targetChapterNumber: draft.chapter_number, reason: draft.reason }]);
    }
  }, []);

  // 发送状态 ref：防止并发发送（自动发送/手动发送竞态时 state 闭包来不及更新）
  const sendingRef = useRef(false);
  const streamCtrlRef = useRef<AbortController | null>(null);
  const revealRef = useRef<SmoothStreamRevealer | null>(null);
  const activeTurnRef = useRef<number | null>(null);
  const stopRequestedRef = useRef(false);
  const resumeLookupRef = useRef<number | null>(null);
  const requestTokenRef = useRef(0);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;

  // 组件卸载时中断未完成的流
  useEffect(() => {
    return () => {
      streamCtrlRef.current?.abort();
      revealRef.current?.cancel();
    };
  }, []);

  const send = useCallback(
    async (override?: string) => {
      const trimmed = dedupeRepeatedQuestion(override ?? '');
      if (!trimmed || sendingRef.current) return false;
      const requestToken = ++requestTokenRef.current;
      const requestStoryId = storyIdRef.current;
      const isCurrentRequest = () =>
        requestTokenRef.current === requestToken && storyIdRef.current === requestStoryId;
      const quote = getQuote();
      const options = {
        endpointId: getEndpointId?.(),
        quote: quote?.text ?? undefined,
        chapterContext: (getChapterContent?.() ?? '').slice(0, 6000),
        chapterNumber: currentChapterNumber ?? undefined,
      };
      // 新建会话也属于本次发送；第一次 await 前锁定，防连续发送创建两个会话。
      sendingRef.current = true;
      setSending(true);
      stopRequestedRef.current = false;

      // 没有会话时自动新建（豆包式体验：打开即可直接聊，无需手动点新对话）
      let convId: number | null = getActiveConvId();
      if (convId === null) {
        try {
          const conv = await createConversation(storyId);
          if (!isCurrentRequest()) return false;
          setConversations((prev) => [conv, ...prev]);
          setActiveConvId(conv.id);
          convId = conv.id;
        } catch (err) {
          if (isCurrentRequest()) {
            sendingRef.current = false;
            setSending(false);
            toast.error(errorMessage(err, '新建对话失败'));
          }
          return false;
        }
      }
      if (!isCurrentRequest()) return false;
      if (stopRequestedRef.current) {
        sendingRef.current = false;
        setSending(false);
        return false;
      }
      const userMsg: ConversationMessage = {
        id: -Date.now(),
        role: 'user',
        content: trimmed,
        quote: quote?.text ?? null,
        created_at: new Date().toISOString(),
      };
      // AI 回复占位气泡（流式填充）
      const placeholder: ConversationMessage = {
        id: -Date.now() - 1,
        role: 'assistant',
        content: '',
        quote: null,
        created_at: new Date().toISOString(),
      };
      setMessages((m) => [...m, userMsg, placeholder]);
      setToolStatus('');
      setToolSteps([]);
      setArtifacts([]);

      const ctrl = new AbortController();
      streamCtrlRef.current = ctrl;

      // 更新占位气泡内容（思考提示/工具过程/流式文本共用）
      const updatePlaceholder = (content: string) => {
        if (!isCurrentRequest()) return;
        setMessages((m) =>
          m.map((x) => (x.id === placeholder.id ? { ...x, content } : x)),
        );
      };
      const revealer = createSmoothStreamRevealer(updatePlaceholder);
      revealRef.current = revealer;

      let collected = '';
      let failed = false;
      let cancelled = false;
      let writePreviewActive = false;
      try {
        const requestId = crypto.randomUUID();
        let turn: ConversationTurn | null = null;
        for (let attempt = 0; attempt < 3; attempt++) {
          try {
            turn = await startConversationTurn(convId, trimmed, options, requestId, ctrl.signal);
            break;
          } catch (err) {
            if (ctrl.signal.aborted) throw err;
            const latest = await getLatestConversationTurn(convId).catch(() => null);
            if (latest?.request_id === requestId) {
              turn = latest;
              break;
            }
            if (attempt === 2 || (err instanceof Error && 'status' in err && Number(err.status) < 500)) throw err;
            await new Promise((resolve) => setTimeout(resolve, 1000 * (attempt + 1)));
          }
        }
        if (!turn) throw new Error('任务未被服务端接受');
        if (!isCurrentRequest()) {
          revealer.cancel();
          return false;
        }
        activeTurnRef.current = turn.id;
        onQuoteSent();
        onMessageAccepted?.(trimmed);
        if (stopRequestedRef.current) {
          ctrl.abort();
          void stopConversationTurn(turn.id).catch((err) => toast.error(errorMessage(err, '停止任务失败')));
        }
        for await (const ev of streamConversationTurnLive(turn, ctrl.signal, (reconnecting) => {
          if (isCurrentRequest()) setToolStatus(reconnecting ? '连接中断，正在重新连接…' : '');
        })) {
          if (!isCurrentRequest()) break;
          if (ev.event === 'thinking') {
            // 首包：清空占位，MessageBubble 显示三点动画（豆包风格）
            updatePlaceholder('');
          } else if (ev.event === 'tool') {
            // 工具调用过程：轻量状态行（检索中/写入中/已写入）
            let payload: ConversationTurn['tool_events'][number] = {};
            try {
              payload = JSON.parse(ev.data);
            } catch {
              /* 忽略解析失败 */
            }
            if (payload.status === 'start') {
              setToolStatus(payload.message || '');
              // 工作过程卡片：新增一行「进行中」
              setToolSteps((prev) => [
                ...prev,
                {
                  id: Date.now() + Math.random(),
                  name: payload.name || '',
                  status: 'running',
                  message: payload.message || '',
                },
              ]);
              // write_chapter 开始：通知父级切到目标章节，准备接收正文流
              if (payload.name === 'write_chapter') {
                writePreviewActive = payload.chapter_number != null;
                onWriteStart?.(payload.chapter_number ?? null);
              }
            } else if (payload.status === 'done') {
              // 工作过程卡片：标记完成 + 结果摘要
              setToolSteps((prev) =>
                prev.map((s) =>
                  s.status === 'running'
                    ? { ...s, status: 'done', message: payload.message || '' }
                    : s,
                ),
              );
              // 检测报告 → 报告工件：解析分数（如「8.5/10」「85分」），完整报告可展开
              const report = (payload as { report?: string }).report;
              if (report && payload.name) {
                const m = report.match(/(\d+(?:\.\d+)?)\s*(?:\/\s*10|分)/);
                const score = m ? Math.min(parseFloat(m[1]), 10) : null;
                setArtifacts((prev) => [
                  ...prev,
                  { id: Date.now() + Math.random(), kind: 'report', name: payload.name || '', score, report },
                ]);
              }
              // write_chapter 完成：先收流（编辑器停在完整正文上），再走落库通知
              if (payload.name === 'write_chapter') {
                writePreviewActive = false;
                onWriteEnd?.();
              }
              // 写作工具落库成功 → 章节工件（撤销/打开入口）
              if (
                payload.action &&
                payload.chapter_id != null &&
                payload.chapter_number != null
              ) {
                const info: AiWriteInfo = {
                  action: payload.action,
                  chapterId: payload.chapter_id,
                  chapterNumber: payload.chapter_number,
                };
                setArtifacts((prev) => [
                  ...prev,
                  { id: Date.now() + Math.random(), kind: 'chapter', ...info },
                ]);
                onChaptersChanged?.(info);
              }
              setToolStatus(payload.message || '');
            } else if (payload.status === 'failed') {
              retainToolDrafts([payload]);
              // 工作过程卡片：标记失败 + 错误信息
              setToolSteps((prev) =>
                prev.map((s) =>
                  s.status === 'running'
                    ? { ...s, status: 'failed', message: payload.message || '工具执行失败' }
                    : s,
                ),
              );
              // 工具检索失败：提示用户，AI 会基于现有信息回答
              setToolStatus(payload.message || '');
              // 写引擎异常：编辑器里有半截流式正文，回滚重载
              if (payload.name === 'write_chapter') {
                writePreviewActive = false;
                onWriteEnd?.(true);
              }
            }
          } else if (ev.event === 'chapter_delta') {
            // 写引擎流式增量 → 父级把正文实时流入编辑器
            onWriteDelta?.(ev.data);
          } else if (ev.event === 'delta') {
            setToolStatus('');
            collected += ev.data;
            revealer.setTarget(collected);
          } else if (ev.event === 'reply_snapshot') {
            collected = ev.data;
            revealer.setTarget(collected);
          } else if (ev.event === 'done') {
            setToolStatus('');
            collected = ev.data || collected;
            revealer.setTarget(collected);
            // 排除模型写给作者的「未落库说明/操作建议」等非正文长文本，避免误生成可入库草稿卡
            if (ev.suggestSave && looksLikeProseDraft(collected)) {
              setArtifacts((prev) => [
                ...prev,
                { id: Date.now() + Math.random(), kind: 'draft', text: collected.trim() },
              ]);
            }
          } else if (ev.event === 'error') {
            setToolStatus('');
            failed = true;
            toast.error(ev.data || 'AI 回复失败');
          } else if (ev.event === 'cancelled') {
            cancelled = true;
          }
        }
      } catch (err) {
        if (ctrl.signal.aborted) {
          // 用户主动停止：保留已生成部分，并在没有正文时给出准确状态。
          cancelled = true;
        } else {
          failed = true;
          toast.error(errorMessage(err, '发送失败，请重试'));
        }
      } finally {
        // 任务/连接结束但缺少 write_chapter 的 done/failed（停止、崩溃或断线）时，
        // 必须丢弃半截预览并退出“写作中”，否则编辑器会一直拒绝作者保存。
        if (writePreviewActive && storyIdRef.current === requestStoryId) onWriteEnd?.(true);
        if (isCurrentRequest()) {
          streamCtrlRef.current = null;
          activeTurnRef.current = null;
          stopRequestedRef.current = false;
        }
      }

      if (!isCurrentRequest()) {
        revealer.cancel();
        return false;
      }

      // 用最终内容替换占位（停止/失败时保留已生成部分）
      const wasCancelled = cancelled || ctrl.signal.aborted;
      const finalContent = collected.trim()
        ? wasCancelled
          ? `${collected}\n\n（已停止生成）`
          : collected
        : wasCancelled
          ? '（已停止生成）'
          : failed
            ? '（AI 回复失败）'
            : '（AI 没有返回内容）';
      await revealer.finish(finalContent);
      if (revealRef.current === revealer) revealRef.current = null;
      if (!isCurrentRequest()) return false;
      setMessages((m) =>
        m.map((x) =>
          x.id === placeholder.id
            ? {
                ...x,
                content: finalContent,
              }
            : x,
        ),
      );
      setSending(false);
      sendingRef.current = false;
      setToolStatus('');

      // 服务端消息为准，避免断线恢复时把乐观占位当作真实历史保存。
      try {
        const detail = await getConversation(convId);
        if (isCurrentRequest() && detail.messages.at(-1)?.role === 'assistant') {
          setMessages(detail.messages);
        }
      } catch {
        /* 局部内容仍保留在气泡中，稍后重进会重新拉取 */
      }

      // 刷新会话列表（首条消息后后端异步生成标题，重拉以显示）
      try {
        const list = await listConversations(storyId);
        if (isCurrentRequest()) setConversations(list);
      } catch {
        /* 列表刷新失败不影响主流程 */
      }
      return isCurrentRequest() && !failed && !wasCancelled;
    },
    [
      storyId,
      getChapterContent,
      currentChapterNumber,
      onWriteStart,
      onWriteDelta,
      onWriteEnd,
      onChaptersChanged,
      setMessages,
      setConversations,
      setActiveConvId,
      getActiveConvId,
      getQuote,
      onQuoteSent,
      onMessageAccepted,
      getEndpointId,
      retainToolDrafts,
    ],
  );

  const resume = useCallback(async (conversationId: number, savedMessages: ConversationMessage[]) => {
    if (sendingRef.current || resumeLookupRef.current === conversationId) return;
    resumeLookupRef.current = conversationId;
    const lookupToken = requestTokenRef.current;
    const requestStoryId = storyIdRef.current;
    const isCurrentLookup = () => !sendingRef.current && requestTokenRef.current === lookupToken
      && storyIdRef.current === requestStoryId && getActiveConvId() === conversationId;
    let turn: ConversationTurn | null;
    try {
      turn = await getLatestConversationTurn(conversationId);
    } catch {
      if (resumeLookupRef.current === conversationId) resumeLookupRef.current = null;
      return; // 会话消息已由调用者加载；服务恢复后再次打开可重新附着
    }
    if (resumeLookupRef.current === conversationId) resumeLookupRef.current = null;
    if (!isCurrentLookup()) return;
    if (turn) retainToolDrafts(turn.tool_events);
    if (!turn || !isActiveConversationTurn(turn)) {
      // 会话详情与任务终态可能在两个请求之间竞态；以最新消息为准。
      if (turn) {
        const detail = await getConversation(conversationId).catch(() => null);
        if (detail && isCurrentLookup()) setMessages(detail.messages);
      }
      return;
    }

    const requestToken = ++requestTokenRef.current;
    const isCurrentRequest = () =>
      requestTokenRef.current === requestToken && storyIdRef.current === requestStoryId
      && getActiveConvId() === conversationId;
    const placeholderId = -(1_000_000_000 + turn.id);
    setMessages((messages) => {
      const base = messages.length ? messages : savedMessages;
      const last = base.at(-1);
      const userMessage: ConversationMessage[] = last?.role === 'user' && last.content === turn.content
        ? []
        : [{ id: placeholderId - 1, role: 'user', content: turn.content, quote: null, created_at: turn.created_at }];
      return [...base, ...userMessage, {
        id: placeholderId, role: 'assistant', content: turn.reply,
        quote: null, created_at: turn.created_at,
      }];
    });
    setSending(true);
    sendingRef.current = true;
    setToolStatus('');
    setToolSteps([]);
    setArtifacts([]);
    stopRequestedRef.current = false;
    activeTurnRef.current = turn.id;
    const ctrl = new AbortController();
    streamCtrlRef.current = ctrl;
    const updateStreamPlaceholder = (content: string) => {
      if (!isCurrentRequest()) return;
      setMessages((messages) => messages.map((message) =>
        message.id === placeholderId ? { ...message, content } : message));
    };
    const revealer = createSmoothStreamRevealer(updateStreamPlaceholder, turn.reply);
    revealRef.current = revealer;
    let collected = '';
    let failed = false;
    let cancelled = false;
    let writePreviewActive = false;
    try {
      for await (const ev of streamConversationTurn(turn, ctrl.signal, (reconnecting) => {
        if (isCurrentRequest()) setToolStatus(reconnecting ? '连接中断，正在重新连接…' : '');
      })) {
        if (!isCurrentRequest()) {
          revealer.cancel();
          return;
        }
        if (ev.event === 'tool') {
          const tool = JSON.parse(ev.data) as ConversationTurn['tool_events'][number];
          if (tool.status === 'start') {
            setToolStatus(tool.message || '');
            setToolSteps((prev) => [...prev, {
              id: Date.now() + Math.random(), name: tool.name || '',
              status: 'running', message: tool.message || '',
            }]);
            if (tool.name === 'write_chapter') {
              writePreviewActive = tool.chapter_number != null;
              onWriteStart?.(tool.chapter_number ?? null);
            }
          } else if (tool.status === 'done') {
            setToolSteps((prev) => prev.map((step) => step.status === 'running'
              ? { ...step, status: 'done', message: tool.message || '' } : step));
            if (tool.name === 'write_chapter') {
              writePreviewActive = false;
              onWriteEnd?.();
            }
            if (tool.action && tool.chapter_id != null && tool.chapter_number != null) {
              const info: AiWriteInfo = {
                action: tool.action, chapterId: tool.chapter_id, chapterNumber: tool.chapter_number,
              };
              setArtifacts((prev) => [...prev, { id: Date.now() + Math.random(), kind: 'chapter', ...info }]);
              onChaptersChanged?.(info);
            }
          } else if (tool.status === 'failed') {
            retainToolDrafts([tool]);
            setToolSteps((prev) => prev.map((step) => step.status === 'running'
              ? { ...step, status: 'failed', message: tool.message || '工具执行失败' } : step));
            if (tool.name === 'write_chapter') {
              writePreviewActive = false;
              onWriteEnd?.(true);
            }
          }
        } else if (ev.event === 'chapter_delta') {
          onWriteDelta?.(ev.data);
        } else if (ev.event === 'delta') {
          collected += ev.data;
          revealer.setTarget(collected);
        } else if (ev.event === 'reply_snapshot' || ev.event === 'done') {
          collected = ev.data;
          revealer.setTarget(collected);
          if (ev.event === 'done' && ev.suggestSave && looksLikeProseDraft(collected)) {
            setArtifacts((prev) => [...prev, { id: Date.now() + Math.random(), kind: 'draft', text: collected.trim() }]);
          }
        } else if (ev.event === 'cancelled') {
          cancelled = true;
        } else if (ev.event === 'error') {
          failed = true;
          toast.error(ev.data);
        }
      }
    } catch (err) {
      if (ctrl.signal.aborted) cancelled = true;
      else {
        failed = true;
        toast.error(errorMessage(err, '恢复对话失败'));
      }
    } finally {
      if (writePreviewActive && storyIdRef.current === requestStoryId) onWriteEnd?.(true);
      if (isCurrentRequest()) {
        streamCtrlRef.current = null;
        activeTurnRef.current = null;
        stopRequestedRef.current = false;
      }
    }
    if (!isCurrentRequest()) {
      revealer.cancel();
      return;
    }
    cancelled ||= ctrl.signal.aborted;
    await revealer.finish(
      collected || (cancelled ? '（已停止生成）' : failed ? '（AI 回复失败）' : turn.reply),
    );
    if (revealRef.current === revealer) revealRef.current = null;
    if (!isCurrentRequest()) return;
    setSending(false);
    sendingRef.current = false;
    setToolStatus('');
    const detail = await getConversation(conversationId).catch(() => null);
    if (isCurrentRequest() && detail?.messages.at(-1)?.role === 'assistant') {
      setMessages(detail.messages);
    } else if (isCurrentRequest() && (failed || cancelled)) {
      setMessages((messages) => messages.map((message) => message.id === placeholderId
        ? { ...message, content: collected || (cancelled ? '（已停止生成）' : '（AI 回复失败）') }
        : message));
    }
    const list = await listConversations(storyId).catch(() => null);
    if (list && isCurrentRequest()) setConversations(list);
  }, [getActiveConvId, onChaptersChanged, onWriteDelta, onWriteEnd, onWriteStart, retainToolDrafts, setConversations, setMessages, storyId]);

  const stop = () => {
    stopRequestedRef.current = true;
    revealRef.current?.cancel();
    const turnId = activeTurnRef.current;
    // 创建请求完成前仍需取得 turnId，避免留下无法停止的后台任务。
    if (turnId != null) {
      streamCtrlRef.current?.abort();
      void stopConversationTurn(turnId).catch((err) => toast.error(errorMessage(err, '停止任务失败')));
    }
  };

  // 故事/会话切换：作废进行中的请求、中断流，并清空本轮过程与工件状态
  // （工件属于会话上下文，切走后残留会污染新会话的消息列表）
  const reset = useCallback(() => {
    requestTokenRef.current += 1;
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
    revealRef.current?.cancel();
    revealRef.current = null;
    activeTurnRef.current = null;
    stopRequestedRef.current = false;
    resumeLookupRef.current = null;
    sendingRef.current = false;
    setSending(false);
    setToolStatus('');
    setToolSteps([]);
    setArtifacts([]);
  }, []);

  const dismissDraft = useCallback((id: number) => {
    setArtifacts((prev) => {
      const target = prev.find((a) => a.id === id && a.kind === 'draft');
      if (target && target.kind === 'draft') settledDraftsRef.current.add(draftKey(target.targetChapterNumber, target.text));
      return prev.filter((a) => a.id !== id);
    });
  }, []);

  // ── 撤销最近一次 AI 写入（最新章节工件）──
  // create=删除新建章节；append/rewrite=恢复该章最新版本快照（写入前自动存的旧内容）
  const handleUndoWrite = async () => {
    const target = [...artifacts].reverse().find((a) => a.kind === 'chapter');
    if (!target || target.kind !== 'chapter') return;
    const info: AiWriteInfo = {
      action: target.action,
      chapterId: target.chapterId,
      chapterNumber: target.chapterNumber,
    };
    setArtifacts((prev) => prev.filter((a) => a.id !== target.id));
    try {
      if (info.action === 'create') {
        await deleteChapter(info.chapterId);
      } else {
        const revs = await listChapterRevisions(info.chapterId);
        if (revs.length > 0) {
          const res = await restoreChapterRevision(info.chapterId, revs[0].id);
          // 撤销 = 服务端把正文改回去了：令牌跟着走，不然下次自动保存会拿旧令牌撞 409
          observeVersion(info.chapterId, res.content_version);
        } else {
          toast.warning('该章没有历史版本可恢复');
        }
      }
      toast.success(`已撤销第${info.chapterNumber}章的写入`);
    } catch (err) {
      setArtifacts((prev) => [...prev, { id: Date.now() + Math.random(), kind: 'chapter', ...info }]);
      toast.error(errorMessage(err, '撤销失败'));
    }
    // 带 info 通知父级：若撤销的目标正是当前打开的章节，需重载编辑器，
    // 否则本地旧缓冲会在自动保存时把已撤销的内容写回服务器。
    onChaptersChanged?.(info);
  };

  const markDraftSettled = (id: number, targetChapterNumber: number | undefined, text: string) => {
    settledDraftsRef.current.add(draftKey(targetChapterNumber, text));
    setArtifacts((prev) => prev.filter((a) => a.id !== id));
  };

  // ── 草稿工件：保存为新章节（仅无明确目标章号的通用草稿可用，防短剧错存成第61集） ──
  const handleSaveNew = async (artifactId: number) => {
    const draft = artifacts.find((a) => a.id === artifactId && a.kind === 'draft');
    if (!draft || draft.kind !== 'draft') return;
    if (draft.targetChapterNumber != null) {
      toast.info(`这份草稿属于第${draft.targetChapterNumber}${unit}，请点「写入第${draft.targetChapterNumber}${unit}」`);
      return;
    }
    const reply = stripMarkdownHeadings(draft.text);
    let createdId: number | null = null;
    try {
      const ch = await createNextChapter(storyId);
      createdId = ch.id;
      const saved = ch.content_version != null
        ? await saveChapterContent(
          ch.id,
          textToHtml(reply),
          undefined,
          { baseVersion: ch.content_version },
        )
        : await saveChapterContent(ch.id, textToHtml(reply));
      observeVersion(ch.id, saved.content_version);
      markDraftSettled(artifactId, draft.targetChapterNumber, draft.text);
      toast.success(`已保存为第${ch.chapter_number}${unit}`);
    } catch (err) {
      // 建章成功但写入正文失败：清理孤儿章，避免空章节残留
      if (createdId != null) {
        deleteChapter(createdId).catch(() => {});
      }
      toast.error(errorMessage(err, '保存失败'));
    }
    onChaptersChanged?.();
  };

  // ── 草稿工件：写入草稿原本对应的第 N 章 / 第 N 集 ──
  const handleWriteToChapter = async (artifactId: number) => {
    const draft = artifacts.find((a) => a.id === artifactId && a.kind === 'draft');
    if (!draft || draft.kind !== 'draft') return;
    const targetNum = draft.targetChapterNumber ?? currentChapterNumber;
    if (targetNum == null) {
      toast.error('无法确定要写入的章节号');
      return;
    }
    try {
      const chapters = await listChapters(storyId);
      const target = chapters.find((c) => c.chapter_number === targetNum);
      if (!target) {
        toast.error(`找不到第${targetNum}${unit}`);
        return;
      }
      const fresh = await getChapter(target.id);
      observeVersion(fresh.id, fresh.content_version);
      const serverPlain = (fresh.novel_content ?? '').replace(/<[^>]+>/g, '').trim();
      const editorText = currentChapterId === fresh.id ? (getChapterContent?.() ?? '').replace(/<[^>]+>/g, '').trim() : '';
      const hasExisting = Boolean(serverPlain || editorText);
      const nextHtml = draftBodyToHtml(draft.text, unit);
      if (hasExisting && !window.confirm(`第 ${targetNum} ${unit}已有正文。点「确定」用这份草稿覆盖原正文（原稿会自动保留历史版本），点「取消」放弃本次写入。`)) {
        return;
      }
      const saved = await saveChapterContent(fresh.id, nextHtml, undefined, { baseVersion: fresh.content_version });
      observeVersion(fresh.id, saved.content_version);
      markDraftSettled(artifactId, draft.targetChapterNumber, draft.text);
      toast.success(`已写入第 ${targetNum} ${unit}`);
      onChaptersChanged?.({
        action: 'rewrite',
        chapterId: fresh.id,
        chapterNumber: fresh.chapter_number,
      });
    } catch (err) {
      toast.error(errorMessage(err, `写入第${targetNum}${unit}失败`));
    }
  };

  // ── 草稿工件：追加到当前章节 ──
  const handleAppendToCurrent = async (artifactId: number) => {
    const draft = artifacts.find((a) => a.id === artifactId && a.kind === 'draft');
    if (!draft || draft.kind !== 'draft') return;
    if (!currentChapterId) {
      toast.error(`当前没有打开的${unit === '集' ? '剧集' : '章节'}`);
      return;
    }
    if (draft.targetChapterNumber != null && currentChapterNumber !== draft.targetChapterNumber) {
      toast.error(`草稿属于第${draft.targetChapterNumber}${unit}，不能追加到当前第${currentChapterNumber ?? '–'}${unit}；草稿仍保留`);
      return;
    }
    try {
      const fresh = await getChapter(currentChapterId);
      observeVersion(fresh.id, fresh.content_version);
      // 追加保留原 HTML 标签，仅在末尾拼接草稿段落；避免把编辑器富文本再剥成纯文本
      const currentHtml = fresh.novel_content || '<p></p>';
      const additionHtml = draftBodyToHtml(draft.text, unit);
      const mergedHtml = `${currentHtml}${additionHtml}`;
      const saved = await saveChapterContent(currentChapterId, mergedHtml, undefined, {
        baseVersion: fresh.content_version ?? getVersion(currentChapterId),
      });
      observeVersion(currentChapterId, saved.content_version);
      markDraftSettled(artifactId, draft.targetChapterNumber, draft.text);
      toast.success(`已追加到第 ${fresh.chapter_number} ${unit}`);
      onChaptersChanged?.({
        action: 'append',
        chapterId: currentChapterId,
        chapterNumber: fresh.chapter_number,
      });
    } catch (err) {
      toast.error(errorMessage(err, '追加失败'));
    }
  };

  return {
    sending,
    toolStatus,
    toolSteps,
    artifacts,
    send,
    resume,
    stop,
    reset,
    dismissDraft,
    handleUndoWrite,
    handleSaveNew,
    handleAppendToCurrent,
    handleWriteToChapter,
  };
}
