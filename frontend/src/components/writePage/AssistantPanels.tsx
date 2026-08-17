/**
 * 写作页右侧 AI 助手面板。
 * - TopBar：编辑器顶部 AI 操作工具条
 * - RightAssistant：右侧栏（记忆 / AI 对话 双 Tab）
 *
 * V3：记忆 Tab 改为扁平信息流（MemoryDashboard），不再点卡片进子面板。
 * 子面板（大纲偏离/时间线/脑图）保留为「更多分析」入口。
 */
import { useEffect, useState } from 'react';
import {
  BrainCircuit,
  CheckCircle2,
  ClipboardCheck,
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
import AppModal from '../shared/AppModal';
import ForeshadowingPanel from './ForeshadowingPanel';
import AssistantChatPanel, { type ChatQuote } from './AssistantChatPanel';
import CheckupPanel from './CheckupPanel';
import MemoryDashboard from './MemoryDashboard';
import type { RecallResult } from './useWritingRecall';

type AssistantTab = 'analysis' | 'chat' | 'checkup';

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
  pendingAskQuote?: ChatQuote | null;
  onAskQuoteConsumed?: () => void;
  recall?: RecallResult | null;
  recallLoading?: boolean;
  onRecallCharacter?: (name: string) => void;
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
  pendingAskQuote,
  onAskQuoteConsumed,
  recall,
  recallLoading,
  onRecallCharacter,
}: RightAssistantProps) {
  const [activeTab, setActiveTab] = useState<AssistantTab>('chat');
  const [activePanel, setActivePanel] = useState<string | null>(null);

  // pendingAskQuote -> 切对话 Tab
  useEffect(() => {
    if (pendingAskQuote) {
      setActiveTab('chat');
      setActivePanel(null);
    }
  }, [pendingAskQuote?.capturedAt]);

  if (collapsed) {
    return (
      <aside className="assistant-shell hidden h-full w-10 shrink-0 flex-col items-center gap-1.5 border-l border-stone-200 bg-white py-2 lg:flex">
        <button onClick={onToggle} title="展开 AI 助手" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-stone-500 transition hover:bg-stone-50 hover:text-stone-900">
          <PanelRightOpen size={15} />
        </button>
      </aside>
    );
  }

  return (
    <aside className={`assistant-shell ${mobile ? 'flex' : 'hidden lg:flex'} h-full w-full flex-col overflow-hidden rounded-lg border-l border-stone-200 bg-white`}>
      <div className="flex h-16 shrink-0 items-center gap-3 border-b border-stone-200 px-4">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--c-brand)] text-white">
          <Sparkles size={16} strokeWidth={1.8} />
        </span>
        <span className="min-w-0">
          <span className="block font-display text-[15px] font-bold leading-tight text-stone-900">AI 助手</span>
          <span className="mt-1 block truncate text-[10px] text-stone-400">理解当前作品与章节</span>
        </span>
        <button onClick={onToggle} title="收起助手" className="ml-auto flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-stone-400 transition hover:bg-stone-50 hover:text-stone-700">
          <PanelRightClose size={16} strokeWidth={1.8} />
        </button>
      </div>

      <div className="grid h-12 shrink-0 grid-cols-3 gap-1 border-b border-stone-200 px-3 py-1.5" role="tablist" aria-label="助手页面">
        <TabBtn active={activeTab === 'chat'} onClick={() => { setActiveTab('chat'); setActivePanel(null); }}>
          <MessageCircle size={14} /> AI 对话
        </TabBtn>
        <TabBtn active={activeTab === 'analysis' && !activePanel} onClick={() => { setActiveTab('analysis'); setActivePanel(null); }}>
          <BrainCircuit size={14} /> 记忆
        </TabBtn>
        <TabBtn active={activeTab === 'checkup'} onClick={() => { setActiveTab('checkup'); setActivePanel(null); }}>
          <ClipboardCheck size={14} /> 体检
        </TabBtn>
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
            recall={recall}
            recallLoading={recallLoading}
            onRecallCharacter={onRecallCharacter}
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

        {/* 体检 Tab：章节机械检查（无需 LLM） */}
        <div hidden={activeTab !== 'checkup'} className="h-full">
          <CheckupPanel getChapterContent={getChapterContent} />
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
      role="tab"
      aria-selected={active}
      className={`relative flex min-w-0 items-center justify-center gap-1.5 rounded-md px-1 text-[11px] transition-colors ${
        active
          ? 'bg-[var(--c-brand-faint)] font-semibold text-[var(--c-brand)]'
          : 'text-stone-500 hover:bg-stone-50 hover:text-stone-800'
      }`}
    >
      {children}
      {active && <span aria-hidden="true" className="absolute inset-x-4 bottom-0 h-0.5 rounded-full bg-[var(--c-brand)]" />}
    </button>
  );
}

// ─── 子面板（详情弹窗内容） ───
const PANEL_TITLES: Record<string, string> = {
  foreshadowing: '伏笔追踪',
};

function SubPanelRenderer({
  activePanel,
  storyId,
}: {
  activePanel: string;
  storyId: number;
}) {
  if (activePanel === 'foreshadowing') {
    return (
      <div className="px-4 pb-4"><ForeshadowingPanel storyId={storyId} /></div>
    );
  }
  return null;
}
