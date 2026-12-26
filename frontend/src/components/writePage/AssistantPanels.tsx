import { ChapterPlanButton } from './ChapterPlan';
/**
 * 写作页右侧 AI 助手面板。
 * - TopBar：编辑器顶部 AI 操作工具条
 * - RightAssistant：右侧栏（记忆 / AI 对话 双 Tab）
 *
 * V3：记忆 Tab 改为扁平信息流（MemoryDashboard），不再点卡片进子面板。
 * 子面板（大纲偏离/时间线/脑图）保留为「更多分析」入口。
 */
import { Fragment, useEffect } from 'react';
import {
  BookMarked,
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
import AssistantChatPanel from './AssistantChatPanel';
import MemoryDashboard from './MemoryDashboard';
import { useAssistantStore } from './assistantStore';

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
  batchStatus?: {
    label: string;
    cancelling?: boolean;
    onStop?: () => void;
  } | null;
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
  batchStatus,
}: TopBarProps) {
  const saveMeta: Record<SaveState, { label: string; className: string }> = {
    idle: { label: '未保存', className: 'text-[var(--c-text-mute)]' },
    saving: { label: '保存中…', className: 'text-amber-600' },
    saved: { label: '已保存', className: 'text-[var(--c-brand-hover)]' },
    error: { label: '保存失败', className: 'text-rose-600' },
    // 与保存失败区分：不是网络问题，是这章在别处被改过（见 useChapterSwitch 冲突处理）
    conflict: { label: '有冲突', className: 'text-amber-700' },
  };
  const saveLabel = saveMeta[saveState];
  return (
    <header className="wp2-mid-tools">
      <div className="wp2-tools">
        {AI_BUTTONS.map(({ action, label, icon: Icon, hint, needSelection }) => {
          const disabled = Boolean(aiBusy) || (needSelection && !hasSelection);
          const wait = needSelection && !hasSelection;
          return (
            <Fragment key={action}>
              <button
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  if (action === 'rewrite' && onOpenReplace) {
                    onOpenReplace();
                    return;
                  }
                  onAI(action);
                }}
                disabled={disabled}
                title={wait ? '先在正文里选中一段，再点续写情节' : hint}
                className={`wp2-tool ${wait ? 'wait' : 'ready'}`}
              >
                {aiBusy === action ? <Loader2 size={12} className="animate-spin" /> : <Icon size={12} />}
                {label}
              </button>
            </Fragment>
          );
        })}
        {aiBusy && (
          <button
            onClick={onAbortAI}
            title="停止生成"
            className="wp2-stop"
          >
            <StopCircle size={12} /> 停止
          </button>
        )}
      </div>
      <div className="wp2-mid-meta">
        {batchStatus && (
          <span className="wp-topbar-batch" role="status">
            <Loader2 size={11} className="animate-spin text-[var(--c-brand)]" />
            <span>{batchStatus.label}</span>
            {batchStatus.onStop && (
              <button
                type="button"
                disabled={batchStatus.cancelling}
                onClick={batchStatus.onStop}
              >
                {batchStatus.cancelling ? '停止中…' : '停止'}
              </button>
            )}
          </span>
        )}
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
// 会话数据与上行事件全部走 assistantStore（zustand），组件只保留布局壳 props：
// collapsed（折叠态渲染窄条）/ mobile（移动端 overlay 布局）/ onToggle（收起展开）。
interface RightAssistantProps {
  collapsed: boolean;
  mobile?: boolean;
  onToggle: () => void;
}

export function RightAssistant({
  collapsed,
  mobile = false,
  onToggle,
}: RightAssistantProps) {
  const session = useAssistantStore((s) => s.session);
  const actions = useAssistantStore((s) => s.actions);
  const activeTab = useAssistantStore((s) => s.activeTab);
  const setActiveTab = useAssistantStore((s) => s.setActiveTab);
  const activePanel = useAssistantStore((s) => s.activePanel);
  const setActivePanel = useAssistantStore((s) => s.setActivePanel);
  const pendingAskQuote = useAssistantStore((s) => s.pendingAskQuote);
  const autoSendChat = useAssistantStore((s) => s.autoSendChat);
  const setAutoSendChat = useAssistantStore((s) => s.setAutoSendChat);

  // pendingAskQuote / autoSendChat -> 切对话 Tab
  useEffect(() => {
    if (pendingAskQuote || autoSendChat) {
      setActiveTab('chat');
      setActivePanel(null);
    }
  }, [pendingAskQuote?.capturedAt, autoSendChat, setActivePanel, setActiveTab]);

  if (collapsed) {
    return (
      <aside className="assistant-shell wp2-assistant hidden h-full w-10 shrink-0 flex-col items-center gap-1.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] py-2 lg:flex" aria-label="懒懒">
        <button onClick={onToggle} title="展开懒懒" className="wp2-icon-btn">
          <PanelRightOpen size={15} />
        </button>
        <span className="wp2-assistant-rail-name">懒懒在这儿</span>
      </aside>
    );
  }

  // 会话未就绪（storyId 为 null）时整块不挂载子面板。
  // 原因：MemoryDashboard / AssistantChatPanel / SubPanelRenderer 都在挂载时
  // 按 storyId 立即取数，若此时传来哨兵值会打出一串 `/api/stories/0/...` 404。
  // 保留同宽壳，避免布局跳动。
  if (session.storyId == null) {
    return (
      <aside className={`assistant-shell wp2-assistant ${mobile ? 'flex' : 'hidden lg:flex'} h-full w-full flex-col overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-[var(--hv2-shadow-2)]`} />
    );
  }

  return (
    <aside className={`assistant-shell wp2-assistant ${mobile ? 'flex' : 'hidden lg:flex'} h-full w-full flex-col overflow-hidden rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-[var(--hv2-shadow-2)]`} aria-label="懒懒">
      <div className="wp2-p-head">
        <span className="popup-panda-blink" role="img" aria-label="懒懒眨眼" />
        <span className="min-w-0">
          <span className="wp2-p-title block leading-tight">懒懒</span>
          <span className="wp2-ai-sub block truncate">你的写作伙伴</span>
        </span>
        <div className="sp">
          {!session.isScript && session.currentChapterNumber != null && (
            <ChapterPlanButton key={session.storyId + ':' + session.currentChapterId + ':' + session.currentChapterNumber}
              storyId={session.storyId} chapterNumber={session.currentChapterNumber} />
          )}
          <button onClick={onToggle} title="收起懒懒" className="wp2-icon-btn">
            <PanelRightClose size={16} strokeWidth={1.8} />
          </button>
        </div>
      </div>

      <div
        className="wp2-tabs"
        role="tablist"
        aria-label="懒懒页面"
        data-active-tab={activeTab === 'chat' ? 'chat' : 'analysis'}
      >
        <TabBtn active={activeTab === 'chat'} onClick={() => { setActiveTab('chat'); setActivePanel(null); }}>
          <MessageCircle size={14} /> 对话
        </TabBtn>
        <TabBtn active={activeTab === 'analysis' && !activePanel} onClick={() => { setActiveTab('analysis'); setActivePanel(null); }}>
          <BookMarked size={14} /> 作品记忆
        </TabBtn>
      </div>

      {/* 内容区 */}
      <div className="wp2-tab-content flex-1 min-h-0">
        {/* 记忆 Tab：扁平信息流 */}
        <div
          className={`wp2-tab-panel h-full${activeTab === 'analysis' && !activePanel ? ' on' : ''}`}
          data-tab="analysis"
          aria-hidden={activeTab !== 'analysis' || Boolean(activePanel)}
        >
          <MemoryDashboard
            key={session.storyId + ':' + session.currentChapterId}
            onLocateQuote={actions.onLocateQuote}
            onGoChapter={actions.onViewMemoryChapter}
            storyId={session.storyId}
            chapterId={session.currentChapterId ?? null}
            chapterNumber={session.currentChapterNumber ?? null}
            onOpenAnalysis={(key) => setActivePanel(key)}
            onGoSettings={actions.onGoToSettings}
            onOpenWorld={actions.onOpenWorld}
            recall={session.recall}
            recallLoading={session.recallLoading}
            onRecallCharacter={actions.onRecallCharacter}
            refreshKey={session.graphRefreshKey}
          />
        </div>

        {/* 对话 Tab：始终挂载，不中断流式 */}
        <div
          className={`wp2-tab-panel h-full${activeTab === 'chat' ? ' on' : ''}`}
          data-tab="chat"
          aria-hidden={activeTab !== 'chat'}
        >
          <AssistantChatPanel
            storyId={session.storyId}
            pendingQuote={pendingAskQuote ?? null}
            onQuoteConsumed={actions.onAskQuoteConsumed}
            getChapterContent={session.getChapterContent}
            currentChapterId={session.currentChapterId}
            currentChapterNumber={session.currentChapterNumber}
            onChaptersChanged={actions.onChaptersChanged}
            autoSend={autoSendChat}
            onAutoSendConsumed={() => setAutoSendChat(null)}
            onWriteStart={actions.onWriteStart}
            onWriteDelta={actions.onWriteDelta}
            onWriteEnd={actions.onWriteEnd}
            onLocateQuote={actions.onLocateQuote}
            onApplyParagraphDiff={actions.onApplyParagraphDiff}
            currentStyleTemplateId={session.currentStyleTemplateId}
            onStyleTemplateChanged={actions.onStyleTemplateChanged}
            postWriteNudge={session.postWriteNudge}
            onOpenPostInterview={actions.onOpenPostInterview}
            onSnoozePostNudge={actions.onSnoozePostNudge}
            onDismissPostNudge={actions.onDismissPostNudge}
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
            storyId={session.storyId}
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
