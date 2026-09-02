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
  Loader2,
  MessageCircle,
  PanelRightClose,
  PanelRightOpen,

  StopCircle,
} from 'lucide-react';
import type { AIAction } from '../../lib/api';
import { AI_BUTTONS } from './types';
import type { SaveState } from './types';
import AppModal from '../shared/AppModal';
import ForeshadowingPanel from './ForeshadowingPanel';
import AssistantChatPanel, { type AiWriteInfo, type ChatQuote } from './AssistantChatPanel';
import MemoryDashboard from './MemoryDashboard';
import type { RecallResult } from './useWritingRecall';

type AssistantTab = 'analysis' | 'chat';

// ─── TopBar ──────────────────────────────────────
interface TopBarProps {
  onAI: (action: AIAction) => void;
  /** 「替换」按钮改为打开章节内查找替换弹窗 */
  onOpenReplace?: () => void;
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
  onOpenReplace,
  aiBusy,
  hasSelection,
  onAbortAI,
  inlineCompleteEnabled,
  onToggleInlineComplete,
  wordCount,
  saveState,
}: TopBarProps) {
  const saveMeta: Record<SaveState, { label: string; className: string }> = {
    idle: { label: '未保存', className: 'text-[var(--c-text-mute)]' },
    saving: { label: '保存中…', className: 'text-amber-600' },
    saved: { label: '已保存', className: 'text-[var(--c-brand-hover)]' },
    error: { label: '保存失败', className: 'text-rose-600' },
  };
  const saveLabel = saveMeta[saveState];
  return (
    <header className="wp2-mid-tools">
      <div className="wp2-tools">
        {AI_BUTTONS.map(({ action, label, icon: Icon, hint, needSelection }) => {
          const disabled = Boolean(aiBusy) || (needSelection && !hasSelection);
          const wait = needSelection && !hasSelection;
          return (
            <button
              key={action}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                if (action === 'rewrite' && onOpenReplace) {
                  onOpenReplace();
                  return;
                }
                onAI(action);
              }}
              disabled={disabled}
              title={wait ? '先选中正文后可用' : hint}
              className={`wp2-tool ${wait ? 'wait' : 'ready'}`}
            >
              {aiBusy === action ? <Loader2 size={12} className="animate-spin" /> : <Icon size={12} />}
              {label}
            </button>
          );
        })}
        {aiBusy && (
          <button
            onClick={onAbortAI}
            title="停止 AI 生成"
            className="wp2-stop"
          >
            <StopCircle size={12} /> 停止
          </button>
        )}
      </div>
      <div className="wp2-mid-meta">
        <span title="正文字数">{wordCount} 字</span>
        <span className={`inline-flex items-center gap-1 whitespace-nowrap ${saveLabel.className}`} aria-live="polite">
          {saveState === 'saving' ? <Loader2 size={11} className="animate-spin" /> : <CheckCircle2 size={11} />}
          {saveLabel.label}
        </span>
        <button
          onClick={onToggleInlineComplete}
          title={inlineCompleteEnabled ? '关闭智能补全' : '开启智能补全'}
          className={`wp2-switch ${inlineCompleteEnabled ? 'on' : ''}`}
        >
          智能补全
          <i />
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
  /** AI 对话通过工具写入章节后通知外部刷新章节树（附写入信息） */
  onChaptersChanged?: (info?: AiWriteInfo) => void;
  /** AI 向导落地：自动发送首条消息驱动对话撰写第一章 */
  autoSendChat?: string | null;
  /** 写引擎流式事件 → 外部把正文实时流入编辑器 */
  onWriteStart?: (chapterNumber: number | null) => void;
  onWriteDelta?: (text: string) => void;
  onWriteEnd?: (reload?: boolean) => void;
  /** 跳转创作工作流（大纲弹窗「去工作流编辑」） */
  onOpenWorkflow?: () => void;
  /** 写完章后递增，记忆Tab收到后轮询图谱状态并自动刷新 */
  graphRefreshKey?: number;
  /** 当前作品已应用的风格模板 id（null=默认规则） */
  currentStyleTemplateId?: number | null;
  /** 风格模板应用完成（选中/取消）后通知父级 */
  onStyleTemplateChanged?: (templateId: number | null) => void;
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
  autoSendChat,
  onChaptersChanged,
  onWriteStart,
  onWriteDelta,
  onWriteEnd,
  onOpenWorkflow,
  graphRefreshKey,
  currentStyleTemplateId,
  onStyleTemplateChanged,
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
      <aside className="assistant-shell hidden h-full w-10 shrink-0 flex-col items-center gap-1.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] py-2 lg:flex">
        <button onClick={onToggle} title="展开 AI 助手" className="wp2-icon-btn">
          <PanelRightOpen size={15} />
        </button>
      </aside>
    );
  }

  return (
    <aside className={`assistant-shell ${mobile ? 'flex' : 'hidden lg:flex'} h-full w-full flex-col overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-[var(--hv2-shadow-2)]`}>
      <div className="wp2-p-head">
        <span className="wp2-seal-ai">
          <img src="/icons/lazily-logo-icon-brown.png" alt="" className="w-6 h-6 object-contain" />
        </span>
        <span className="min-w-0">
          <span className="wp2-p-title block leading-tight">AI 副笔</span>
          <span className="wp2-ai-sub block truncate">理解当前作品与章节 · 朱批待命</span>
        </span>
        <div className="sp">
          <button onClick={onToggle} title="收起助手" className="wp2-icon-btn">
            <PanelRightClose size={16} strokeWidth={1.8} />
          </button>
        </div>
      </div>

      <div className="wp2-tabs" role="tablist" aria-label="助手页面">
        <TabBtn active={activeTab === 'chat'} onClick={() => { setActiveTab('chat'); setActivePanel(null); }}>
          <MessageCircle size={14} /> AI 对话
        </TabBtn>
        <TabBtn active={activeTab === 'analysis' && !activePanel} onClick={() => { setActiveTab('analysis'); setActivePanel(null); }}>
          <BrainCircuit size={14} /> 记忆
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
            refreshKey={graphRefreshKey}
          />
        </div>

        {/* 对话 Tab：始终挂载，不中断流式 */}
        <div hidden={activeTab !== 'chat'} className="h-full">
          <AssistantChatPanel
            storyId={storyId}
            pendingQuote={pendingAskQuote ?? null}
            onQuoteConsumed={onAskQuoteConsumed}
            getChapterContent={getChapterContent}
            currentChapterId={currentChapterId}
            currentChapterNumber={currentChapterNumber}
            onChaptersChanged={onChaptersChanged}
            autoSend={autoSendChat}
            onWriteStart={onWriteStart}
            onWriteDelta={onWriteDelta}
            onWriteEnd={onWriteEnd}
            onOpenWorkflow={onOpenWorkflow}
            currentStyleTemplateId={currentStyleTemplateId}
            onStyleTemplateChanged={onStyleTemplateChanged}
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
      className={`wp2-tab ${active ? 'on' : ''}`}
    >
      {children}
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
