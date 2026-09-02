/**
 * 写作页右侧栏的「AI 对话」Tab 内容。
 *
 * 设计（产品）：
 * - 对话按故事持久化（ai_conversations 表）：断断续续写作时跨天保留
 * - 「+新对话」= 新建会话（旧会话保留在列表，可切换回看）
 * - 会话标题由后端 AI 根据首条消息自动总结
 * - 引用气泡：选中文字 → 浮气泡点「询问」→ 以引用形式承接
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowUp,
  ArrowUpRight,
  AudioLines,
  BrainCircuit,
  Check,
  ChevronDown,
  FilePlus,
  History,
  ListTree,
  Loader2,
  Plus,
  Quote,
  ShieldCheck,

  Square,
  Target,
  Trash2,
  Undo2,
  Wrench,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import {
  listConversations,
  createConversation,
  getConversation,
  deleteConversation,
  streamConversationMessage,
  type ConversationSummary,
  type ConversationMessage,
} from '../../lib/api/conversations';
import {
  createNextChapter,
  deleteChapter,
  listChapterRevisions,
  listChapters,
  restoreChapterRevision,
  saveChapterContent,
  type Chapter,
} from '../../lib/api/chapters';
import { getOutline, type OutlineNode } from '../../lib/api/outlines';
import { listTaskModels, setTaskModel } from '../../lib/api/taskModels';
import { listLLMEndpoints, type LLMEndpoint } from '../../lib/api';
import StyleTemplateModal from './StyleTemplateModal';

/** AI 通过工具写入章节的信息（前端用于刷新目录/编辑器与撤销） */
export interface AiWriteInfo {
  action: 'create' | 'append' | 'rewrite' | 'fill' | 'revise';
  chapterId: number;
  chapterNumber: number;
}

export interface ChatQuote {
  /** 选中的原文（用作引用气泡显示）。 */
  text: string;
  /** ProseMirror 位置，用作未来回跳定位（V2）。 */
  from: number;
  to: number;
  /** 用户输入这条消息时（询问按钮按下时）的时间戳，去重用。 */
  capturedAt: number;
}

interface Props {
  /** 当前故事 id（对话按故事持久化） */
  storyId: number;
  /** 从父级（WritePage）传入的待处理"询问"引用：变化时插入新的引用气泡到输入框上方 */
  pendingQuote?: ChatQuote | null;
  /** 引用消费完毕通知父级清空 pending */
  onQuoteConsumed?: () => void;
  /**
   * 取当前正文（章节内容）。AI 调用时把它作为 context 传给后端。
   */
  getChapterContent?: () => string;
  /** 当前正在编辑的章节 id / 章节号（「追加到当前章节」与编辑器重载用） */
  currentChapterId?: number | null;
  currentChapterNumber?: number | null;
  /**
   * AI 通过工具写入章节后（create_chapter / append_to_chapter / rewrite_chapter）通知父级。
   */
  onChaptersChanged?: (info?: AiWriteInfo) => void;
  /**
   * 面板加载完成后自动发送的首条消息（AI 向导落地后驱动对话撰写第一章）。
   * 自动发送会新建会话（不混入旧对话），发送一次后即消费。
   */
  autoSend?: string | null;
  /**
   * 写引擎（write_chapter）流式事件 → 父级把正文实时流入编辑器：
   * onWriteStart：开始写第 N 章（切到该章准备接收）；
   * onWriteDelta：正文增量；
   * onWriteEnd(reload?)：写完收起；reload=true 表示写入失败，编辑器需回滚重载。
   */
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  /** 跳转到创作工作流（大纲弹窗里的「去工作流编辑」按钮） */
  onOpenWorkflow?: () => void;
  /** 当前作品已应用的风格模板 id（null=默认规则） */
  currentStyleTemplateId?: number | null;
  /** 风格模板应用完成（选中/取消）后通知父级 */
  onStyleTemplateChanged?: (templateId: number | null) => void;
}

/** 纯文本转编辑器可识别的 HTML（按空行分段，一段一个 <p>，段内多句；转义特殊字符） */
export function textToHtml(text: string): string {
  const paras = text
    .split(/\n\s*\n/)
    .map((p) => p.replace(/\s*\n\s*/g, '').trim())
    .filter(Boolean);
  if (!paras.length) return '<p></p>';
  return paras
    .map((p) => `<p>${p.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</p>`)
    .join('');
}

/** 兑底保存前轻度清洗：去掉 Markdown 标题行（正文里出现概率极低） */
function stripMarkdownHeadings(text: string): string {
  return text
    .split('\n')
    .filter((line) => !/^#{1,6}\s/.test(line.trim()))
    .join('\n')
    .trim();
}

/** 工具名 → 中文标签（工作过程卡片展示） */
function toolLabel(name: string): string {
  const map: Record<string, string> = {
    search_character: '查询角色',
    search_world_state: '查询世界状态',
    search_chapter_content: '阅读章节正文',
    get_story_outline: '阅读大纲',
    plan_chapter: '规划本章节拍',
    write_chapter: '撰写章节正文',
    create_chapter: '创建新章节',
    append_to_chapter: '续写章节',
    rewrite_chapter: '重写章节',
    revise_chapter: '修订章节',
    check_chapter: '一致性自检',
    check_appeal: '商业验收',
    update_progress: '更新创作进度',
  };
  return map[name] ?? '调用工具';
}

/** 单条工具调用记录（工作过程卡片） */
interface ToolStep {
  id: number;
  name: string;
  status: 'running' | 'done' | 'failed';
  message: string;
}

const QUOTE_PREVIEW_MAX = 80;

/** 会话标题展示：最多 6 个字，超出省略号（「新对话」无辨识度，列表里靠内容标题区分）。 */
function shortTitle(title: string, max = 6): string {
  const t = (title || '').trim();
  if (!t) return '新对话';
  return t.length > max ? `${t.slice(0, max)}…` : t;
}

export default function AssistantChatPanel({
  storyId,
  pendingQuote,
  onQuoteConsumed,
  getChapterContent,
  currentChapterId,
  currentChapterNumber,
  onChaptersChanged,
  autoSend,
  onWriteStart,
  onWriteDelta,
  onWriteEnd,
  onOpenWorkflow,
  currentStyleTemplateId,
  onStyleTemplateChanged,
}: Props) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState('');
  const [activeQuote, setActiveQuote] = useState<ChatQuote | null>(null);
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [convListOpen, setConvListOpen] = useState(false);
  // 工具执行进度文案（流式气泡内展示，如「正在写新章节…」「已写入第3章」）
  const [toolStatus, setToolStatus] = useState('');
  // 本轮 AI 调用工具的完整过程（工作过程卡片：用户能看到 AI 在干什么）
  const [toolSteps, setToolSteps] = useState<ToolStep[]>([]);
  // 本轮 AI 通过工具写入的章节信息（用于显示「已写入 + 撤销」）
  const [lastWrite, setLastWrite] = useState<AiWriteInfo | null>(null);
  // 兑底：疑似写了正文但未落库（suggest_save），待用户确认保存的正文
  const [pendingSave, setPendingSave] = useState<string | null>(null);
  // 大纲弹窗
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [outlineData, setOutlineData] = useState<{
    nodes: OutlineNode[];
    chapters: Chapter[];
  } | null>(null);
  // 风格模板弹窗
  const [styleModalOpen, setStyleModalOpen] = useState(false);
  // 当前风格模板名（选中后按钮展示）；挂载时若已有应用的模板，拉一次名字补上
  const [styleTemplateName, setStyleTemplateName] = useState<string | null>(null);
  useEffect(() => {
    if (currentStyleTemplateId == null || styleTemplateName != null) return;
    let cancelled = false;
    void (async () => {
      try {
        const { listPromptTemplates } = await import('../../lib/api/promptTemplates');
        const scopes = ['public', 'favorites', 'mine'] as const;
        for (const s of scopes) {
          const rows = await listPromptTemplates(s);
          const found = rows.find((r) => r.id === currentStyleTemplateId);
          if (found && !cancelled) { setStyleTemplateName(found.name); return; }
        }
      } catch { /* 取不到名字就保持默认文案 */ }
    })();
    return () => { cancelled = true; };
  }, [currentStyleTemplateId, styleTemplateName]);
  // 对话底部：模型切换器（agent 槽位）
  const [textEndpoints, setTextEndpoints] = useState<LLMEndpoint[]>([]);
  const [agentEndpointId, setAgentEndpointId] = useState<number | null>(null);
  const [agentModelName, setAgentModelName] = useState('');
  const [modelMenuOpen, setModelMenuOpen] = useState(false);

  // 加载端点与 agent 槽位路由（显示当前对话模型名）
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [tms, eps] = await Promise.all([listTaskModels(), listLLMEndpoints()]);
        if (cancelled) return;
        const text = eps.filter((e) => e.kind === 'text');
        setTextEndpoints(text);
        const agentId = tms.find((t) => t.task === 'agent')?.endpoint_id ?? null;
        setAgentEndpointId(agentId);
        const name =
          agentId != null
            ? text.find((e) => e.id === agentId)?.name
            : text.find((e) => e.is_active)?.name;
        setAgentModelName(name || '未配置');
      } catch {
        /* 静默 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSwitchModel = async (id: number | null) => {
    const prevId = agentEndpointId;
    const prevName = agentModelName;
    const name =
      id != null
        ? textEndpoints.find((e) => e.id === id)?.name
        : textEndpoints.find((e) => e.is_active)?.name;
    setAgentEndpointId(id);
    setAgentModelName(name || '未配置');
    setModelMenuOpen(false);
    try {
      await setTaskModel('agent', id);
    } catch (err) {
      setAgentEndpointId(prevId);
      setAgentModelName(prevName);
      toast.error(errorMessage(err, '切换模型失败'));
    }
  };
  // 检测报告（check_chapter / check_appeal 的完整结果，不依赖 agent 转述）
  const [checkReports, setCheckReports] = useState<{ id: number; name: string; report: string }[]>([]);
  // 发送状态 ref：防止并发发送（自动发送/手动发送竞态时 state 闭包来不及更新）
  const sendingRef = useRef(false);
  const lastQuoteRef = useRef<number | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const streamCtrlRef = useRef<AbortController | null>(null);
  const requestTokenRef = useRef(0);
  const loadTokenRef = useRef(0);
  const stickToBottomRef = useRef(true);
  const storyIdRef = useRef(storyId);
  storyIdRef.current = storyId;
  // 自动发送（AI 向导落地）：渲染期同步入 ref，保证 storyId effect 里
  // loadConversations 能读到（不打开旧会话），发送一次后 doneRef 防重。
  const autoSendRef = useRef<string | null>(null);
  const autoSendDoneRef = useRef(false);
  if (autoSend && !autoSendDoneRef.current) {
    autoSendRef.current = autoSend;
  }

  const activeTitle = conversations.find((c) => c.id === activeConvId)?.title ?? '新对话';

  const openConversation = useCallback(async (convId: number) => {
    const requestedStoryId = storyIdRef.current;
    try {
      const detail = await getConversation(convId);
      if (storyIdRef.current !== requestedStoryId) return;
      setActiveConvId(detail.id);
      setMessages(detail.messages);
      setToolSteps([]);
      setConvListOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '加载对话失败'));
    }
  }, []);

  // 加载会话列表 + 自动打开最近一个
  const loadConversations = useCallback(async (openLatest: boolean) => {
    const requestedStoryId = storyId;
    const loadToken = ++loadTokenRef.current;
    try {
      const list = await listConversations(storyId);
      if (loadToken !== loadTokenRef.current || storyIdRef.current !== requestedStoryId) return;
      setConversations(list);
      if (openLatest && list.length > 0) {
        await openConversation(list[0].id);
      }
    } catch {
      // 后端不可用时保持空状态
    } finally {
      setLoading(false);
    }
  }, [storyId, openConversation]);

  useEffect(() => {
    requestTokenRef.current += 1;
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
    loadTokenRef.current += 1;
    stickToBottomRef.current = true;
    setLoading(true);
    setMessages([]);
    setActiveConvId(null);
    setActiveQuote(null);
    setSending(false);
    lastQuoteRef.current = null;
    void loadConversations(!autoSendRef.current);
  }, [storyId, loadConversations]);

  const handleNewConversation = useCallback(async () => {
    try {
      const conv = await createConversation(storyId);
      setConversations((prev) => [conv, ...prev]);
      setActiveConvId(conv.id);
      setMessages([]);
      setConvListOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '新建对话失败'));
    }
  }, [storyId]);

  const handleDeleteConversation = useCallback(
    async (convId: number) => {
      try {
        await deleteConversation(convId);
        setConversations((prev) => prev.filter((c) => c.id !== convId));
        if (activeConvId === convId) {
          setActiveConvId(null);
          setMessages([]);
          // 打开剩余最近一个
          const rest = conversations.filter((c) => c.id !== convId);
          if (rest.length > 0) openConversation(rest[0].id);
        }
      } catch (err) {
        toast.error(errorMessage(err, '删除对话失败'));
      }
    },
    [activeConvId, conversations, openConversation],
  );

  // 接收来自 SelectionAIBubble 的"询问"事件（capturedAt 去重）
  useEffect(() => {
    if (!pendingQuote) return;
    if (lastQuoteRef.current === pendingQuote.capturedAt) return;
    lastQuoteRef.current = pendingQuote.capturedAt;
    setActiveQuote(pendingQuote);
    onQuoteConsumed?.();
    queueMicrotask(() => inputRef.current?.focus());
  }, [pendingQuote, onQuoteConsumed]);

  // 自动滚到底
  useEffect(() => {
    const el = scrollerRef.current;
    if (el && stickToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, sending]);

  // 组件卸载时中断未完成的流
  useEffect(() => {
    return () => streamCtrlRef.current?.abort();
  }, []);

  // AI 向导落地：会话列表加载完成后自动发送首条消息（新建会话 + 驱动对话写第1章）
  // 之后的章节由作者在对话里手动指挥（“生成第二章”“继续写”等），不自动接力。
  useEffect(() => {
    if (loading || autoSendDoneRef.current) return;
    const msg = autoSendRef.current;
    if (!msg) return;
    autoSendDoneRef.current = true;
    autoSendRef.current = null;
    void send(msg);
  }, [loading]);

  const send = async (override?: string) => {
    const trimmed = (override ?? input).trim();
    if (!trimmed || sendingRef.current) return;
    const requestToken = ++requestTokenRef.current;
    const requestStoryId = storyId;
    const isCurrentRequest = () =>
      requestTokenRef.current === requestToken && storyIdRef.current === requestStoryId;

    // 没有会话时自动新建（豆包式体验：打开即可直接聊，无需手动点新对话）
    let convId = activeConvId;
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
    const userMsg: ConversationMessage = {
      id: -Date.now(),
      role: 'user',
      content: trimmed,
      quote: activeQuote?.text ?? null,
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
    setInput('');
    setActiveQuote(null);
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
          quote: activeQuote?.text ?? undefined,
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
  };

  const stop = () => {
    streamCtrlRef.current?.abort();
    streamCtrlRef.current = null;
  };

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

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const fillPrompt = (prompt: string) => {
    setInput(prompt);
    queueMicrotask(() => inputRef.current?.focus());
  };

  const handleScrollerScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  };

  // 打开大纲弹窗（大纲树 + 每章已写/未写状态）
  const openOutline = async () => {
    try {
      const [o, chs] = await Promise.all([getOutline(storyId), listChapters(storyId)]);
      setOutlineData({ nodes: o.nodes, chapters: chs });
      setOutlineOpen(true);
    } catch {
      toast.error('大纲加载失败');
    }
  };

  /** 大纲树渲染：卷分组 + 章节号 + 已写/未写状态（叶子顺序=章节号） */
  const renderOutlineTree = () => {
    const data = outlineData;
    if (!data) return null;
    const { nodes, chapters } = data;
    const byNum = new Map(chapters.map((c) => [c.chapter_number, c]));
    if (nodes.length === 0) {
      if (chapters.length === 0) {
        return <p className="py-6 text-center text-xs text-[var(--c-text-mute)]">还没有大纲和章节</p>;
      }
      return (
        <ul className="space-y-1">
          {chapters.map((c) => {
            const written = !!(c.novel_content || '').trim();
            return (
              <li key={c.id} className="flex items-center gap-2 text-xs">
                <span className="text-[var(--c-text-mute)] tabular-nums">第{c.chapter_number}章</span>
                <span className="font-medium text-[var(--c-text)]">《{c.title}》</span>
                <span className={`ml-auto shrink-0 ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-warning)]'}`}>
                  {written ? '已写' : '未写'}
                </span>
              </li>
            );
          })}
        </ul>
      );
    }
    const children = new Map<string | null, OutlineNode[]>();
    for (const n of nodes) {
      const key = n.parentId;
      if (!children.has(key)) children.set(key, []);
      children.get(key)!.push(n);
    }
    for (const group of children.values()) {
      group.sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
    }
    let idx = 0;
    const rows: React.ReactNode[] = [];
    const walk = (pid: string | null, depth: number) => {
      for (const n of children.get(pid) ?? []) {
        const text = (n.text || '').trim();
        if (!text) continue;
        if (children.has(n.id)) {
          rows.push(
            <div key={n.id} className={`flex items-center gap-1.5 font-semibold text-[var(--c-text)] ${depth ? 'mt-2' : ''}`} style={{ paddingLeft: depth * 14 }}>
              <span className="text-[var(--c-text-mute)]">▍</span>{text.slice(0, 60)}
            </div>,
          );
          walk(n.id, depth + 1);
        } else {
          idx += 1;
          const ch = byNum.get(idx);
          const rawName = text.split(/[:：]/)[0] || '';
          // 去掉大纲文本里的「第N章」前缀，避免与左侧章号重复显示
          const cleanName = rawName.replace(/^第\s*[一二三四五六七八九十百千0-9０-９]+\s*章\s*/, '').trim() || rawName;
          const summary = text.split(/[:：]/).slice(1).join('：') || '';
          const title = ch?.title || cleanName || `第${idx}章`;
          const written = !!(ch?.novel_content || '').trim();
          rows.push(
            <div key={n.id} className="flex items-start gap-2 py-0.5" style={{ paddingLeft: depth * 14 }}>
              <span className="mt-0.5 w-12 shrink-0 text-right text-[10px] tabular-nums text-[var(--c-text-mute)]">第{idx}章</span>
              <span className="min-w-0 flex-1">
                <span className="text-xs font-medium text-[var(--c-text)]">《{title}》</span>
                {summary && <span className="ml-1.5 text-[11px] text-[var(--c-text-mute)]">{summary.slice(0, 40)}</span>}
              </span>
              <span className={`mt-0.5 shrink-0 text-[10px] ${written ? 'text-[var(--c-brand-hover)]' : 'text-[var(--c-warning)]'}`}>
                {written ? '已写' : '未写'}
              </span>
            </div>,
          );
        }
      }
    };
    walk(null, 0);
    return <div className="text-[13px] leading-6">{rows}</div>;
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="wp2-chat-bar">
        <div className="relative flex-1 min-w-0">
          <button
            onClick={() => setConvListOpen((v) => !v)}
            aria-haspopup="menu"
            aria-expanded={convListOpen}
            className="wp2-chat-bar-btn max-w-full"
            title="切换对话"
          >
            <History size={14} className="shrink-0 text-[var(--c-brand)]" />
            <span className="truncate text-[11px] font-semibold">{shortTitle(activeTitle, 12)}</span>
            <ChevronDown size={13} className={`shrink-0 opacity-50 transition-transform ${convListOpen ? 'rotate-180' : ''}`} />
          </button>
          {convListOpen && (
            <div className="absolute left-0 top-full z-20 mt-1 max-h-64 w-full min-w-56 overflow-y-auto rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] py-1 shadow-lg" role="menu">
              {conversations.length === 0 && (
                <div className="px-3 py-2 text-[11px] text-[var(--c-text-mute)]">还没有对话</div>
              )}
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className={`group flex cursor-pointer items-center gap-1 px-3 py-2 transition ${
                    c.id === activeConvId ? 'bg-[var(--c-brand-faint)]' : 'hover:bg-[var(--c-surface-soft)]'
                  }`}
                  onClick={() => openConversation(c.id)}
                >
                  <span className="flex-1 min-w-0 truncate text-xs text-[var(--c-text-soft)]">{shortTitle(c.title, 20)}</span>
                  <span className="text-[10px] text-[var(--c-text-mute)] tabular-nums shrink-0">{c.message_count}</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDeleteConversation(c.id);
                    }}
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[var(--c-text-mute)] opacity-0 transition hover:bg-[color-mix(in_srgb,var(--c-danger)_8%,var(--c-surface))] hover:text-[var(--c-danger)] group-hover:opacity-100"
                    title="删除对话"
                  >
                    <Trash2 size={11} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <button
            onClick={() => void openOutline()}
            title="查看大纲"
            className="wp2-chat-bar-btn"
          >
            <ListTree size={14} />
            大纲
          </button>
          <button
            onClick={handleNewConversation}
            title="新对话"
            className="wp2-chat-bar-btn new"
          >
            <Plus size={14} />
            新对话
          </button>
        </div>
      </div>

      {/* 消息列表 */}
      <div ref={scrollerRef} onScroll={handleScrollerScroll} className="flex-1 space-y-6 overflow-y-auto px-4 py-5">
        {loading ? (
          <div className="h-full min-h-[200px] flex items-center justify-center text-[var(--c-text-mute)]">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : messages.length === 0 ? (
          <div className="flex h-full min-h-[280px] flex-col justify-center px-1">
            <div className="animate-prompt-in mb-5">
              <span className="mb-4 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--c-brand-faint)]">
                <img src="/icons/lazily-logo-icon-brown.png" alt="" className="w-7 h-7 object-contain" />
              </span>
              <div className="font-display text-[18px] font-bold text-[var(--c-text)]">聊聊你的故事</div>
              <div className="mt-1.5 text-[11px] leading-5 text-[var(--c-text-mute)]">基于当前章节和作品记忆，继续梳理创作思路。</div>
            </div>
            <div className="space-y-1">
              {[
                { icon: Target, text: '这个章节的核心冲突是什么？', delay: '0.06s', iconBg: 'bg-sky-50', iconColor: 'text-sky-600' },
                { icon: BrainCircuit, text: '主要角色现在的动机是什么？', delay: '0.16s', iconBg: 'bg-[var(--c-brand-faint)]', iconColor: 'text-[var(--c-brand)]' },
                { icon: AudioLines, text: '这段对话的节奏怎么样？', delay: '0.26s', iconBg: 'bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))]', iconColor: 'text-amber-600' },
              ].map(({ icon: Icon, text, delay, iconBg, iconColor }) => (
                <button
                  key={text}
                  type="button"
                  onClick={() => fillPrompt(text)}
                  style={{ animationDelay: delay }}
                  className="wp2-sug group animate-prompt-in"
                >
                  <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md ${iconBg}`}>
                    <Icon size={13} className={iconColor} />
                  </span>
                  <span className="min-w-0 flex-1">{text}</span>
                  <ArrowUpRight size={13} className="shrink-0 text-[var(--c-text-mute)] transition group-hover:text-[var(--wp2-verm)]" />
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            {messages.map((m) => (
              <MessageBubble
                key={m.id}
                msg={m}
                sending={sending}
                toolStatus={sending && m.role === 'assistant' && m.id < 0 ? toolStatus : undefined}
              />
            ))}
            {/* 检测报告：自检/爽感验收的完整结果，直接可见（不依赖 AI 转述） */}
            {checkReports.map((r) => (
              <div key={r.id} className="animate-message-in rounded-lg border border-sky-200 bg-sky-50/60 px-3 py-2.5">
                <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-sky-700">
                  <ShieldCheck size={11} />
                  {r.name === 'check_appeal' ? '朱批 · 爽感验收' : '朱批 · 一致性自检'}
                </div>
                <div className="whitespace-pre-wrap text-[11px] leading-5 text-[var(--c-text-soft)]">{r.report}</div>
              </div>
            ))}
            {/* 工作过程卡片：AI 调用了哪些工具、结果如何（常驻可见） */}
            {toolSteps.length > 0 && (
              <div className="animate-message-in rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-3 py-2">
                <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold text-[var(--c-text-mute)]">
                  <Wrench size={10} />
                  工作过程
                </div>
                {toolSteps.map((s) => (
                  <div key={s.id} className="flex items-start gap-2 py-0.5 text-[11px] leading-5">
                    {s.status === 'running' ? (
                      <Loader2 size={11} className="mt-1 shrink-0 animate-spin text-[var(--c-brand)]" />
                    ) : s.status === 'done' ? (
                      <Check size={11} className="mt-1 shrink-0 text-[var(--c-brand)]" />
                    ) : (
                      <X size={11} className="mt-1 shrink-0 text-[var(--c-danger)]" />
                    )}
                    <span className="shrink-0 text-[var(--c-text-soft)]">{toolLabel(s.name)}</span>
                    {s.message && (
                      <span className="min-w-0 flex-1 truncate text-[var(--c-text-mute)]">{s.message}</span>
                    )}
                  </div>
                ))}
              </div>
            )}
            {/* 本轮 AI 写入确认 + 撤销入口 */}
            {!sending && lastWrite && (
              <div className="animate-message-in flex items-center gap-2 rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-3 py-2 text-[11px] text-[var(--c-brand-hover)]">
                <FilePlus size={12} className="shrink-0" />
                <span className="min-w-0 flex-1 truncate">
                  {lastWrite.action === 'create' && `已写入第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'append' && `已追加到第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'rewrite' && `已重写第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'revise' && `已修订第${lastWrite.chapterNumber}章`}
                  {lastWrite.action === 'fill' && `已写完第${lastWrite.chapterNumber}章`}
                </span>
                <button
                  type="button"
                  onClick={handleUndoWrite}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold text-[var(--c-brand-hover)] transition hover:bg-[var(--c-brand-faint)]"
                >
                  <Undo2 size={11} />
                  撤销
                </button>
              </div>
            )}
            {/* 兜底保存：疑似写了正文但未落库 */}
            {!sending && pendingSave && (
              <div className="animate-message-in rounded-lg border border-amber-200 bg-[color-mix(in_srgb,var(--c-warning)_8%,var(--c-surface))] p-3">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))]">
                  <FilePlus size={12} />
                  检测到本次生成了章节正文，还没有保存到作品库
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={handleSaveNew}
                    className="rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-amber-700"
                  >
                    保存为新章节
                  </button>
                  <button
                    type="button"
                    onClick={handleAppendToCurrent}
                    disabled={!currentChapterId}
                    title={currentChapterId ? undefined : '当前没有打开的章节'}
                    className="rounded-md border border-amber-300 bg-[var(--c-surface)] px-2.5 py-1 text-[11px] font-semibold text-[color-mix(in_srgb,var(--c-warning)_70%,var(--c-text))] transition hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    追加到当前章节
                  </button>
                  <button
                    type="button"
                    onClick={() => setPendingSave(null)}
                    className="rounded-md px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:bg-amber-100/60"
                  >
                    仅当作草稿，暂不保存
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* 待处理的引用气泡 */}
      {activeQuote && (
        <div className="animate-message-in mx-3 mb-2 flex shrink-0 items-start gap-2 rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-3 py-2">
          <Quote size={12} className="mt-0.5 shrink-0 text-[var(--c-brand)]" />
          <div className="min-w-0 flex-1 text-[11px] leading-relaxed text-[var(--c-text-soft)]">
            <div className="font-semibold mb-0.5">将引用 {activeQuote.text.length} 字：</div>
            <div className="line-clamp-2 text-[var(--c-text-soft)]">
              {activeQuote.text.length > QUOTE_PREVIEW_MAX
                ? activeQuote.text.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : activeQuote.text}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setActiveQuote(null)}
            className="shrink-0 text-[var(--c-text-mute)] transition hover:text-[var(--c-text)]"
            title="移除引用"
          >
            <X size={12} />
          </button>
        </div>
      )}

      {/* 输入栏：输入框内部携带工具行（选择提示词/模型/发送） */}
      <div className="shrink-0 border-t border-[var(--c-border)] px-3 pb-3 pt-2.5">
        <div className="wp2-chat-input">
          <textarea
            id="assistant-chat-input"
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={activeQuote ? '对话模式：关于这段文字，你想问什么？' : '对话模式：输入问题或指令，使用 @ 可关联正文…'}
            rows={1}
            className="min-h-[30px] max-h-32 flex-1 resize-none overflow-auto bg-transparent py-1 text-[12px] leading-6 text-[var(--c-text)] outline-none placeholder:text-[var(--c-text-mute)] disabled:opacity-50"
            disabled={sending}
          />
          {/* 工具行（输入框内部） */}
          <div className="wp2-chat-model-row">
            <button
              onClick={() => setStyleModalOpen(true)}
              title="选择提示词/风格模板：注入写作引擎的文风"
              className="wp2-chat-model-btn"
            >
              {styleTemplateName || '选择提示词'}
              <ChevronDown size={11} />
            </button>
            <div className="wp2-model-picker">
              <button
                className="wp2-chat-model-btn model"
                onClick={() => setModelMenuOpen((v) => !v)}
                aria-expanded={modelMenuOpen}
                aria-haspopup="menu"
                title="切换对话模型（AI 对话槽位）"
              >
                <span className="wp2-model-dot" />
                {agentModelName || '模型'}
                <ChevronDown size={10} className={`transition-transform ${modelMenuOpen ? 'rotate-180' : ''}`} />
              </button>
              {modelMenuOpen && (
                <div className="wp2-model-menu" role="menu">
                  <div className="wp2-model-menu-t">对话模型 · 只影响编排，写作走任务路由</div>
                  <button
                    role="menuitem"
                    className={agentEndpointId == null ? 'on' : ''}
                    onClick={() => void handleSwitchModel(null)}
                  >
                    <span className="wp2-model-menu-name">跟随默认</span>
                    <span className="wp2-model-menu-model">
                      {textEndpoints.find((e) => e.is_active)?.name ?? ''}
                    </span>
                  </button>
                  {textEndpoints.map((ep) => (
                    <button
                      key={ep.id}
                      role="menuitem"
                      className={agentEndpointId === ep.id ? 'on' : ''}
                      onClick={() => void handleSwitchModel(ep.id)}
                    >
                      <span className="wp2-model-menu-name">{ep.name}</span>
                      <span className="wp2-model-menu-model">{ep.model}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <span className="flex-1" />
            <button
              onClick={() => (sending ? stop() : send())}
              disabled={!sending && !input.trim()}
              className={`wp2-chat-send ${sending ? 'stop' : ''}`}
              title={sending ? '停止生成' : '发送（Enter）'}
            >
              {sending ? <Square size={13} /> : <ArrowUp size={15} />}
            </button>
          </div>
        </div>
      </div>

      {/* 大纲弹窗：卷分组 + 章节号 + 已写/未写状态 */}
      {outlineOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 p-4"
          onClick={() => setOutlineOpen(false)}
        >
          <div
            className="flex max-h-[80vh] w-full max-w-lg flex-col rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface,#fdfcf7)] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--c-border)] px-5">
              <ListTree size={15} className="text-[var(--c-brand)]" />
              <span className="text-sm font-semibold text-[var(--c-text)]">作品大纲</span>
              <span className="text-[11px] text-[var(--c-text-mute)]">
                {outlineData ? `${outlineData.chapters.length} 章 · 已写 ${outlineData.chapters.filter((c) => (c.novel_content || '').trim()).length} 章` : ''}
              </span>
              <button onClick={() => setOutlineOpen(false)} className="ml-auto text-[var(--c-text-mute)] transition hover:text-[var(--c-text-soft)]">
                <X size={16} />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto px-5 py-4">
              {outlineData === null ? (
                <div className="flex h-32 items-center justify-center text-[var(--c-text-mute)]">
                  <Loader2 size={16} className="animate-spin" />
                </div>
              ) : (
                renderOutlineTree()
              )}
            </div>
            {onOpenWorkflow && (
              <div className="flex h-12 shrink-0 items-center justify-end gap-2 border-t border-[var(--c-border)] px-5">
                <span className="mr-auto text-[10px] text-[var(--c-text-mute)]">大纲在创作工作流里可编辑、可让 AI 修改</span>
                <button
                  onClick={() => {
                    setOutlineOpen(false);
                    onOpenWorkflow();
                  }}
                  className="brand-button inline-flex items-center gap-1 px-3 py-1.5 text-xs"
                >
                  <ListTree size={12} /> 去工作流编辑
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 风格模板选择器（三栏目：公开/收藏/自定义） */}
      {styleModalOpen && (
        <StyleTemplateModal
          storyId={storyId}
          currentTemplateId={currentStyleTemplateId ?? null}
          onApplied={(id, name) => {
            setStyleTemplateName(name ?? null);
            onStyleTemplateChanged?.(id);
          }}
          onClose={() => setStyleModalOpen(false)}
        />
      )}
    </div>
  );
}

function MessageBubble({ msg, sending, toolStatus }: {
  msg: ConversationMessage;
  sending?: boolean;
  /** 工具执行进度（仅流式中的占位气泡展示） */
  toolStatus?: string;
}) {
  const isUser = msg.role === 'user';
  const streaming = Boolean(sending && msg.id < 0);
  return (
    <div className={`animate-message-in ${isUser ? 'flex justify-end' : 'block'}`}>
      {/* 用户：纸签；AI：朱批眉批 */}
      <div className={isUser ? 'wp2-msg-user max-w-[86%]' : 'wp2-msg-ai'}>
        {!isUser && <div className="wp2-msg-who">副笔 · 朱批</div>}
        {msg.quote && (
          <div className="mb-1.5 rounded-md border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] px-2 py-1 text-[10px] leading-snug text-[var(--c-text-soft)]">
            <div className="mb-0.5 flex items-center gap-1 text-[var(--c-brand)]">
              <Quote size={9} />
              <span className="font-semibold">引用</span>
              <span className="text-[var(--c-brand-hover)]/60">·</span>
              <span>{msg.quote.length} 字</span>
            </div>
            <div className="line-clamp-2">
              {msg.quote.length > QUOTE_PREVIEW_MAX
                ? msg.quote.slice(0, QUOTE_PREVIEW_MAX) + '…'
                : msg.quote}
            </div>
          </div>
        )}
        <div className={isUser ? 'whitespace-pre-wrap text-[12px] leading-6' : undefined}>
          {isUser ? (
            msg.content
          ) : !streaming || msg.content.trim() ? (
            <RichContent text={msg.content} />
          ) : (
            /* 工具执行中：状态文案；无状态则 Kimi 式呼吸圆点 */
            toolStatus ? (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--c-text-soft)]">
                <Loader2 size={11} className="animate-spin text-[var(--c-brand)]" />
                {toolStatus}
              </span>
            ) : (
              <span className="inline-flex h-5 min-w-[48px] items-center gap-1.5 text-[var(--c-text-mute)]">
                <span className="kimi-dot" />
                <span className="kimi-dot" style={{ animationDelay: '0.18s' }} />
                <span className="kimi-dot" style={{ animationDelay: '0.36s' }} />
              </span>
            )
          )}
        </div>
        {/* 正文落定后盖一枚「副笔」印；流式中不盖 */}
        {!isUser && !streaming && msg.content.trim() && (
          <span className="wp2-msg-stamp">副笔</span>
        )}
      </div>
      {/* 已有正文后又开始工具调用（如写完落库）：卡片下方追加状态行 */}
      {!isUser && streaming && toolStatus && msg.content.trim() && (
        <div className="mt-1.5 flex items-center gap-1.5 text-[10px] text-[var(--c-text-mute)]">
          <Loader2 size={10} className="animate-spin text-[var(--c-brand)]" />
          {toolStatus}
        </div>
      )}
    </div>
  );
}

/** 把 AI 回复渲染为 Markdown，其中「【第N章】」出处标记渲染成高亮标签（引用溯源）。
 * remark-gfm：启用 GFM 扩展（表格 / 删除线 / 任务列表 / 自动链接），
 * 否则 AI 输出的 Markdown 表格会原样显示为管道符文本。 */
function RichContent({ text }: { text: string }) {
  const parts = text.split(/(【第\d+章[^】]*】)/g);
  if (parts.length === 1) {
    return (
      <div className="chat-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
      </div>
    );
  }
  return (
    <div className="chat-markdown">
      {parts.map((p, i) =>
        /^【第\d+章[^】]*】$/.test(p) ? (
          <span
            key={i}
            className="mx-0.5 inline-flex cursor-help items-center rounded bg-[var(--c-brand-faint)] px-1 py-px align-middle text-[10px] font-semibold text-[var(--c-brand)]"
            title="AI 回答引用的作品出处（引用溯源）"
          >
            {p.slice(1, -1)}
          </span>
        ) : (
          <ReactMarkdown key={i} remarkPlugins={[remarkGfm]}>{p}</ReactMarkdown>
        ),
      )}
    </div>
  );
}
