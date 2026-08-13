/**
 * 写作页右侧 AI 助手面板。
 * - TopBar：编辑器顶部 AI 操作工具条
 * - RightAssistant：右侧栏（记忆 / AI 对话 双 Tab）
 *
 * V3：记忆 Tab 改为扁平信息流（MemoryDashboard），不再点卡片进子面板。
 * 子面板（大纲偏离/时间线/脑图）保留为「更多分析」入口。
 */
import { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Loader2,
  MessageCircle,
  PanelRightClose,
  PanelRightOpen,
  Sparkles,
  StopCircle,
} from 'lucide-react';
import type { AIAction } from '../../api';
import { AI_BUTTONS } from './types';
import type { SaveState } from './types';
import { consistencyCheck, getGraphStatus } from '../../lib/api/stories';
import AppModal from '../shared/AppModal';
import ForeshadowingPanel from './ForeshadowingPanel';
import ConsistencyPanel from './ConsistencyPanel';
import AssistantChatPanel, { type ChatQuote } from './AssistantChatPanel';
import MemoryDashboard from './MemoryDashboard';

type AssistantTab = 'analysis' | 'chat';

const LS_AUTO_ANALYZE = 'lazilynovel.autoAnalyze';

// ─── TopBar ──────────────────────────────────────
interface TopBarProps {
  onAI: (action: AIAction) => void;
  aiBusy: AIAction | null;
  hasSelection: boolean;
  onAbortAI: () => void;
  inlineCompleteEnabled: boolean;
  onToggleInlineComplete: () => void;
  wordCount: number;
  saveState: SaveState;
}

export function TopBar({
  onAI,
  aiBusy,
  hasSelection,
  onAbortAI,
  inlineCompleteEnabled,
  onToggleInlineComplete,
  wordCount,
  saveState,
}: TopBarProps) {
  const saveMeta: Record<SaveState, { label: string; className: string }> = {
    idle: { label: '未保存', className: 'text-stone-400' },
    saving: { label: '保存中…', className: 'text-amber-600' },
    saved: { label: '已保存', className: 'text-emerald-600' },
    error: { label: '保存失败', className: 'text-rose-600' },
  };
  const saveLabel = saveMeta[saveState];
  return (
    <header className="h-12 border-b border-stone-200/70 px-3 flex items-center justify-between gap-2 shrink-0">
      <div className="flex items-center gap-2 overflow-x-auto">
        {AI_BUTTONS.map(({ action, label, icon: Icon, hint, needSelection, primary }) => {
          const disabled = Boolean(aiBusy) || (needSelection && !hasSelection);
          return (
            <button
              key={action}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => onAI(action)}
              disabled={disabled}
              title={hint}
              className={`inline-flex h-8 items-center gap-1 rounded-md px-3 text-xs font-medium whitespace-nowrap transition disabled:cursor-not-allowed disabled:opacity-40 ${
                primary
                  ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                  : 'bg-stone-50 text-stone-600 hover:bg-stone-100'
              }`}
            >
              {aiBusy === action ? <Loader2 size={13} className="animate-spin" /> : <Icon size={13} />}
              {label}
            </button>
          );
        })}
        {aiBusy && (
          <button
            onClick={onAbortAI}
            title="停止 AI 生成"
            className="inline-flex h-8 items-center gap-1 rounded-md bg-rose-50 px-2.5 text-xs font-medium text-rose-600 hover:bg-rose-100 whitespace-nowrap"
          >
            <StopCircle size={13} /> 停止
          </button>
        )}
      </div>
      <div className="flex items-center gap-2.5 shrink-0">
        <span className="text-xs text-stone-400 tabular-nums" title="正文字数">{wordCount} 字</span>
        <span className={`inline-flex items-center gap-1 text-[11px] whitespace-nowrap ${saveLabel.className}`} aria-live="polite">
          {saveState === 'saving' ? <Loader2 size={11} className="animate-spin" /> : <CheckCircle2 size={11} />}
          {saveLabel.label}
        </span>
        <div className="w-px h-4 bg-stone-200" />
        <button
          onClick={onToggleInlineComplete}
          title={inlineCompleteEnabled ? '关闭智能补全' : '开启智能补全'}
          className={`inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium whitespace-nowrap transition ${
            inlineCompleteEnabled ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100' : 'bg-stone-50 text-stone-500 hover:bg-stone-100'
          }`}
        >
          <Sparkles size={13} />
          智能补全
          <span className={`ml-1 inline-flex h-3.5 w-6 items-center rounded-full transition ${inlineCompleteEnabled ? 'bg-emerald-500 justify-end' : 'bg-stone-300 justify-start'}`}>
            <span className="h-2.5 w-2.5 rounded-full bg-white shadow mx-0.5" />
          </span>
        </button>
      </div>
    </header>
  );
}

// ─── RightAssistant ──────────────────────────────
interface RightAssistantProps {
  collapsed: boolean;
  mobile?: boolean;
  onToggle: () => void;
  onGoToSettings?: () => void;
  storyId: number;
  getChapterContent: () => string;
  currentChapterId?: number | null;
  currentChapterNumber?: number | null;
  currentChapterTitle?: string;
  pendingAskQuote?: ChatQuote | null;
  onAskQuoteConsumed?: () => void;
  onReplaceSentence?: (original: string, suggestion: string) => void;
  onHighlightSentence?: (sentence: string) => void;
}

export function RightAssistant({
  collapsed,
  mobile = false,
  onToggle,
  onGoToSettings,
  storyId,
  getChapterContent,
  currentChapterId,
  currentChapterNumber,
  currentChapterTitle,
  pendingAskQuote,
  onAskQuoteConsumed,
  onReplaceSentence,
  onHighlightSentence,
}: RightAssistantProps) {
  const [activeTab, setActiveTab] = useState<AssistantTab>('chat');
  const [activePanel, setActivePanel] = useState<string | null>(null);
  const [autoChecking, setAutoChecking] = useState(false);
  const [memoryReady, setMemoryReady] = useState<boolean | null>(null);

  // 自动检查开关（localStorage，默认关）
  const autoAnalyze = (() => { try { return localStorage.getItem(LS_AUTO_ANALYZE) === '1'; } catch { return false; } })();
  // useRef 保证 current 跨渲染持久：普通对象 { current: 0 } 每次渲染重建，去重永远失效。
  const lastAutoChapter = useRef(0);

  // 记忆状态
  useEffect(() => {
    let cancelled = false;
    setMemoryReady(null);
    getGraphStatus(storyId)
      .then((s) => { if (!cancelled) setMemoryReady(Boolean(s.built && s.total_entities > 0)); })
      .catch(() => { if (!cancelled) setMemoryReady(null); });
    return () => { cancelled = true; };
  }, [storyId]);

  // 自动一致性检查
  useEffect(() => {
    if (!autoAnalyze || !currentChapterId || memoryReady !== true) return;
    if (getChapterContent().trim().length < 40) return;
    const chId = currentChapterId;
    const t = window.setTimeout(async () => {
      if (lastAutoChapter.current === chId) return;
      lastAutoChapter.current = chId;
      setAutoChecking(true);
      try { await consistencyCheck(chId); } catch { /* 静默 */ }
      finally { setAutoChecking(false); }
    }, 2500);
    return () => window.clearTimeout(t);
  }, [currentChapterId, memoryReady, autoAnalyze, getChapterContent]);

  // pendingAskQuote -> 切对话 Tab
  useEffect(() => {
    if (pendingAskQuote) {
      setActiveTab('chat');
      setActivePanel(null);
    }
  }, [pendingAskQuote?.capturedAt]);

  if (collapsed) {
    return (
      <aside className="hidden xl:flex w-10 shrink-0 h-full rounded-xl bg-white border border-stone-200/80 shadow-sm flex-col items-center py-2 gap-1.5">
        <button onClick={onToggle} title="展开 AI 助手" className="w-8 h-8 rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-900 flex items-center justify-center transition shrink-0">
          <PanelRightOpen size={15} />
        </button>
      </aside>
    );
  }

  return (
    <aside className={`${mobile ? 'flex' : 'hidden xl:flex'} w-full h-full rounded-xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden`}>
      {/* 头部：Tab 切换 + 收起 */}
      <div className="px-3 pt-3 border-b border-stone-100 shrink-0">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-stone-800">AI 助手</span>
          <div className="flex items-center gap-1">
            {autoChecking && <Loader2 size={10} className="animate-spin text-stone-400" />}
            <button onClick={onToggle} title="收起" className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0">
              <PanelRightClose size={14} />
            </button>
          </div>
        </div>
        <div className="flex gap-1 rounded-full bg-stone-100 p-1 mb-2">
          <TabBtn active={activeTab === 'chat'} onClick={() => { setActiveTab('chat'); setActivePanel(null); }}>
            <MessageCircle size={11} /> AI 对话
          </TabBtn>
          <TabBtn active={activeTab === 'analysis' && !activePanel} onClick={() => { setActiveTab('analysis'); setActivePanel(null); }}>
            记忆
          </TabBtn>
        </div>
      </div>

      {/* 内容区 */}
      <div className="flex-1 min-h-0">
        {/* 记忆 Tab：扁平信息流 */}
        <div hidden={activeTab !== 'analysis'} className="h-full">
          <MemoryDashboard
            storyId={storyId}
            chapterId={currentChapterId ?? null}
            chapterNumber={currentChapterNumber ?? null}
            onOpenAnalysis={(key) => setActivePanel(key)}
            onGoSettings={onGoToSettings}
          />
        </div>

        {/* 对话 Tab：始终挂载，不中断流式 */}
        <div hidden={activeTab !== 'chat'} className="h-full">
          <AssistantChatPanel
            storyId={storyId}
            pendingQuote={pendingAskQuote ?? null}
            onQuoteConsumed={onAskQuoteConsumed}
            getChapterContent={getChapterContent}
          />
        </div>
      </div>

      {/* 详情弹窗：全屏居中大卡片，不再挤在右侧栏 */}
      {activePanel && (
        <AppModal
          title={PANEL_TITLES[activePanel] ?? '详情'}
          onClose={() => setActivePanel(null)}
          size="3xl"
        >
          <SubPanelRenderer
            activePanel={activePanel}
            storyId={storyId}
            getChapterContent={getChapterContent}
            currentChapterId={currentChapterId ?? null}
            currentChapterTitle={currentChapterTitle}
            memoryReady={memoryReady}
            onReplaceSentence={onReplaceSentence}
            onHighlightSentence={onHighlightSentence}
          />
        </AppModal>
      )}
    </aside>
  );
}

function TabBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={`flex-1 flex items-center justify-center gap-1 h-7 rounded-full text-xs font-medium transition-all duration-200 ${
        active
          ? 'bg-white text-stone-900 shadow-sm scale-[1.02]'
          : 'text-stone-500 hover:text-stone-800 hover:bg-white/50'
      }`}
    >
      {children}
    </button>
  );
}

// ─── 子面板（详情弹窗内容：仅写时相关的两个） ───
const PANEL_TITLES: Record<string, string> = {
  foreshadowing: '伏笔追踪',
  consistency: '一致性检查',
};

function SubPanelRenderer({
  activePanel,
  storyId,
  getChapterContent,
  currentChapterId,
  currentChapterTitle,
  memoryReady,
  onReplaceSentence,
  onHighlightSentence,
}: {
  activePanel: string;
  storyId: number;
  getChapterContent: () => string;
  currentChapterId: number | null;
  currentChapterTitle?: string;
  memoryReady: boolean | null;
  onReplaceSentence?: (original: string, suggestion: string) => void;
  onHighlightSentence?: (sentence: string) => void;
}) {
  if (activePanel === 'foreshadowing') {
    return (
      <div className="px-4 pb-4"><ForeshadowingPanel storyId={storyId} /></div>
    );
  }
  if (activePanel === 'consistency') {
    if (!currentChapterId) {
      return <div className="px-4 py-8 text-xs text-stone-400 text-center">先打开任一章节再使用</div>;
    }
    return (
      <div className="px-4 pb-4">
        <ConsistencyPanel chapterId={currentChapterId} chapterTitle={currentChapterTitle} getChapterContent={getChapterContent} memoryReady={memoryReady} onReplaceSentence={onReplaceSentence} onHighlightSentence={onHighlightSentence} />
      </div>
    );
  }
  return null;
}
