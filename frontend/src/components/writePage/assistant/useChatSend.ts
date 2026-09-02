/**
 * 对话发送核心逻辑：SSE 流式接收、工具过程、写入撤销、兜底保存。
 * 从 AssistantChatPanel 拆出：主组件保留渲染与对话列表状态，
 * 本 hook 拥有「一轮发送」相关的全部状态与副作用。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  createConversation,
  listConversations,
  streamConversationMessage,
  type ConversationMessage,
  type ConversationSummary,
} from '../../../lib/api/conversations';
import {
  createNextChapter,
  deleteChapter,
  listChapterRevisions,
  restoreChapterRevision,
  saveChapterContent,
} from '../../../lib/api/chapters';
import { errorMessage } from '../../../lib/errors';
import type { AiWriteInfo, ChatQuote, ToolStep } from './types';
import { stripMarkdownHeadings, textToHtml } from './utils';

interface UseChatSendOptions {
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
}

export interface UseChatSendResult {
  sending: boolean;
  /** 工具执行进度文案（流式气泡内展示） */
  toolStatus: string;
  toolSteps: ToolStep[];
  lastWrite: AiWriteInfo | null;
  pendingSave: string | null;
  checkReports: { id: number; name: string; report: string }[];
  send: (override?: string) => Promise<void>;
  stop: () => void;
  /** 故事切换时调用：作废进行中的请求并中断流 */
  reset: () => void;
  /** 关闭兜底保存提示（仅当作草稿） */
  dismissPendingSave: () => void;
  handleUndoWrite: () => Promise<void>;
  handleSaveNew: () => Promise<void>;
  handleAppendToCurrent: () => Promise<void>;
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
  } = opts;

  const [sending, setSending] = useState(false);
  const [toolStatus, setToolStatus] = useState('');
  const [toolSteps, setToolSteps] = useState<ToolStep[]>([]);
  const [lastWrite, setLastWrite] = useState<AiWriteInfo | null>(null);
  const [pendingSave, setPendingSave] = useState<string | null>(null);
  const [checkReports, setCheckReports] = useState<{ id: number; name: string; report: string }[]>([]);

  // 发送状态 ref：防止并发发送（自动发送/手动发送竞态时 state 闭包来不及更新）
  const sendingRef = useRef(false);
  const streamCtrlRef = useRef<AbortController | null>(null);
  const requestTokenRef = useRef(0);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;

  // 组件卸载时中断未完成的流
  useEffect(() => {
    return () => streamCtrlRef.current?.abort();
  }, []);

  const send = useCallback(
    async (override?: string) => {
      const trimmed = (override ?? '').trim();
      if (!trimmed || sendingRef.current) return;
      const requestToken = ++requestTokenRef.current;
      const requestStoryId = storyIdRef.current;
      const isCurrentRequest = () =>
        requestTokenRef.current === requestToken && storyIdRef.current === requestStoryId;

      // 没有会话时自动新建（豆包式体验：打开即可直接聊，无需手动点新对话）
      let convId: number | null = getActiveConvId();
      if (convId === null) {
        try {
          const conv = await createConversation(storyId);
          setConversations((prev) => [conv, ...prev]);
          setActiveConvId(conv.id);
          convId = conv.id;
        } catch (err) {
          toast.error(errorMessage(err, '新建对话失败'));
          return;
        }
      }
      if (!isCurrentRequest()) return;
      const quote = getQuote();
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
      onQuoteSent();
      setSending(true);
      sendingRef.current = true;
      setToolStatus('');
      setToolSteps([]);
      setLastWrite(null);
      setPendingSave(null);
      setCheckReports([]);

      const ctrl = new AbortController();
      streamCtrlRef.current = ctrl;

      // 更新占位气泡内容（思考提示/工具过程/流式文本共用）
      const updatePlaceholder = (content: string) => {
        if (!isCurrentRequest()) return;
        setMessages((m) =>
          m.map((x) => (x.id === placeholder.id ? { ...x, content } : x)),
        );
      };

      let collected = '';
      let failed = false;
      let cancelled = false;
      try {
        for await (const ev of streamConversationMessage(
          convId,
          trimmed,
          {
            quote: quote?.text ?? undefined,
            chapterContext: (getChapterContent?.() ?? '').slice(0, 6000),
          },
          ctrl.signal,
        )) {
          if (!isCurrentRequest()) break;
          if (ev.event === 'thinking') {
            // 首包：清空占位，MessageBubble 显示三点动画（豆包风格）
            updatePlaceholder('');
          } else if (ev.event === 'tool') {
            // 工具调用过程：轻量状态行（检索中/写入中/已写入）
            let payload: {
              status?: string;
              name?: string;
              message?: string;
              action?: AiWriteInfo['action'];
              chapter_id?: number;
              chapter_number?: number;
            } = {};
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
              // 检测报告（自检/爽感验收）：完整结果直接展示，不依赖 agent 转述
              const report = (payload as { report?: string }).report;
              if (report && payload.name) {
                setCheckReports((prev) => [
                  ...prev,
                  { id: Date.now() + Math.random(), name: payload.name || '', report },
                ]);
              }
              // write_chapter 完成：先收流（编辑器停在完整正文上），再走落库通知
              if (payload.name === 'write_chapter') {
                onWriteEnd?.();
              }
              // 写作工具落库成功：记录写入信息（撤销入口）并通知父级刷新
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
                setLastWrite(info);
                onChaptersChanged?.(info);
              }
              setToolStatus(payload.message || '');
            } else if (payload.status === 'failed') {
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
                onWriteEnd?.(true);
              }
            }
          } else if (ev.event === 'chapter_delta') {
            // 写引擎流式增量 → 父级把正文实时流入编辑器
            onWriteDelta?.(ev.data);
          } else if (ev.event === 'delta') {
            setToolStatus('');
            collected += ev.data;
            updatePlaceholder(collected);
          } else if (ev.event === 'done') {
            setToolStatus('');
            collected = ev.data || collected;
            if (ev.suggestSave && collected.trim()) {
              setPendingSave(collected.trim());
            }
          } else if (ev.event === 'error') {
            setToolStatus('');
            failed = true;
            toast.error(ev.data || 'AI 回复失败');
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
        if (isCurrentRequest()) streamCtrlRef.current = null;
      }

      if (!isCurrentRequest()) return;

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

      // 刷新会话列表（首条消息后后端异步生成标题，重拉以显示）
      try {
        const list = await listConversations(storyId);
        setConversations(list);
      } catch {
        /* 列表刷新失败不影响主流程 */
      }
    },
    [
      storyId,
      getChapterContent,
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
    ],
  );

  const stop = () => {
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
  };

  // 故事切换：作废进行中的请求并中断流（由主组件 storyId effect 调用）
  const reset = useCallback(() => {
    requestTokenRef.current += 1;
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
    sendingRef.current = false;
    setSending(false);
  }, []);

  const dismissPendingSave = useCallback(() => setPendingSave(null), []);

  // ── 撤销最近一次 AI 写入 ──
  // create=删除新建章节；append/rewrite=恢复该章最新版本快照（写入前自动存的旧内容）
  const handleUndoWrite = async () => {
    if (!lastWrite) return;
    const info = lastWrite;
    setLastWrite(null);
    try {
      if (info.action === 'create') {
        await deleteChapter(info.chapterId);
      } else {
        const revs = await listChapterRevisions(info.chapterId);
        if (revs.length > 0) {
          await restoreChapterRevision(info.chapterId, revs[0].id);
        } else {
          toast.warning('该章没有历史版本可恢复');
        }
      }
      toast.success(`已撤销第${info.chapterNumber}章的写入`);
    } catch (err) {
      setLastWrite(info);
      toast.error(errorMessage(err, '撤销失败'));
    }
    // 带 info 通知父级：若撤销的目标正是当前打开的章节，需重载编辑器，
    // 否则本地旧缓冲会在自动保存时把已撤销的内容写回服务器。
    onChaptersChanged?.(info);
  };

  // ── 兜底保存：保存为新章节 ──
  const handleSaveNew = async () => {
    if (!pendingSave) return;
    const reply = stripMarkdownHeadings(pendingSave);
    setPendingSave(null);
    let createdId: number | null = null;
    try {
      const ch = await createNextChapter(storyId);
      createdId = ch.id;
      await saveChapterContent(ch.id, textToHtml(reply));
      toast.success(`已保存为第${ch.chapter_number}章`);
    } catch (err) {
      // 建章成功但写入正文失败：清理孤儿章，避免空章节残留
      if (createdId != null) {
        deleteChapter(createdId).catch(() => {});
      }
      toast.error(errorMessage(err, '保存失败'));
    }
    onChaptersChanged?.();
  };

  // ── 兜底保存：追加到当前章节 ──
  const handleAppendToCurrent = async () => {
    if (!pendingSave) return;
    if (!currentChapterId) {
      toast.error('当前没有打开的章节');
      return;
    }
    const reply = pendingSave;
    setPendingSave(null);
    try {
      const existing = (getChapterContent?.() ?? '').trim();
      const merged = existing ? `${existing}\n\n${reply}` : reply;
      await saveChapterContent(currentChapterId, textToHtml(stripMarkdownHeadings(merged)));
      toast.success('已追加到当前章节');
      if (currentChapterNumber != null) {
        // 当前章节内容已变：通知父级刷新编辑器（避免旧缓冲覆盖）
        onChaptersChanged?.({
          action: 'append',
          chapterId: currentChapterId,
          chapterNumber: currentChapterNumber,
        });
        return;
      }
    } catch (err) {
      toast.error(errorMessage(err, '追加失败'));
    }
    onChaptersChanged?.();
  };

  return {
    sending,
    toolStatus,
    toolSteps,
    lastWrite,
    pendingSave,
    checkReports,
    send,
    stop,
    reset,
    dismissPendingSave,
    handleUndoWrite,
    handleSaveNew,
    handleAppendToCurrent,
  };
}
