/**
 * 写作页右侧 AI 助手面板系列。
 * - TopBar：编辑器顶部 AI 操作工具条
 * - RightAssistant：右侧侧边栏（折叠/展开 + 分析/设定 tab 切换）
 * - AssistantAnalysisPanel / AssistantSettingsPanel：tab 内容
 * - AssistantStudioCard / AssistantSettingRow：单元格组件
 * - 大纲偏离度：点击卡片后展开独立面板
 *
 * 这些组件之间的依赖关系：
 *   TopBar (独立)
 *   RightAssistant → AssistantAnalysisPanel / AssistantSettingsPanel
 *   AssistantAnalysisPanel → AssistantStudioCard → OutlineDeviationPanel
 *   AssistantSettingsPanel → AssistantSettingRow
 */
import { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  ChevronRight,
  Loader2,
  Network,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  ScanSearch,
  Sparkles,
  StopCircle,
} from 'lucide-react';
import type { AIAction } from '../../api';
import {
  AI_BUTTONS,
  ASSISTANT_SETTING_ITEMS,
  ASSISTANT_STUDIO_ITEMS,
  ASSISTANT_TABS,
  type AssistantSettingItem,
  type AssistantStudioItem,
  type AssistantTab,
} from './types';
import type { GraphCharacter } from '../../lib/api/stories';
import { listGraphEntities } from '../../lib/api/stories';
import OutlineDeviationPanel from './OutlineDeviationPanel';
import TimelinePanel from './TimelinePanel';
import MindMapPanel from './MindMapPanel';
import PredictionPanel from './PredictionPanel';
import SimulationPanel from './SimulationPanel';
import GraphOverlay from '../GraphOverlay';
import InterviewPanel from './InterviewPanel';
import ForeshadowingPanel from './ForeshadowingPanel';
import ConsistencyPanel from './ConsistencyPanel';
import GraphStatusBar from './GraphStatusBar';
import AssistantChatPanel, { type ChatQuote } from './AssistantChatPanel';

interface TopBarProps {
  onAI: (action: AIAction) => void;
  aiBusy: AIAction | null;
  hasSelection: boolean;
  onAbortAI: () => void;
  inlineCompleteEnabled: boolean;
  onToggleInlineComplete: () => void;
  /** 当前章节正文字数（不含标题），实时更新 */
  wordCount: number;
}

export function TopBar({
  onAI,
  aiBusy,
  hasSelection,
  onAbortAI,
  inlineCompleteEnabled,
  onToggleInlineComplete,
  wordCount,
}: TopBarProps) {
  return (
    <header className="h-12 border-b border-stone-200/70 px-3 flex items-center justify-between gap-2 shrink-0">
      <div className="flex items-center gap-2 overflow-x-auto">
        {AI_BUTTONS.map(({ action, label, icon: Icon, hint, needSelection, primary }) => {
          const disabled = Boolean(aiBusy) || (needSelection && !hasSelection);
          return (
            <button
              key={action}
              // 阻止 mousedown 抢走焦点，否则编辑器选区在点击瞬间被清空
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
        <button
          disabled
          title="AI 检测功能即将开放"
          className="inline-flex h-8 items-center gap-1 rounded-md bg-stone-50 px-3 text-xs font-medium text-stone-400 cursor-not-allowed whitespace-nowrap"
        >
          <ScanSearch size={13} /> AI检测
        </button>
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

      {/* 字数 + 智能补全 */}
      <div className="flex items-center gap-2.5 shrink-0">
        <span className="text-xs text-stone-400 tabular-nums" title="正文字数（不含标题）">
          {wordCount} 字
        </span>
        <div className="w-px h-4 bg-stone-200" />
        <button
          onClick={onToggleInlineComplete}
          title={inlineCompleteEnabled ? '关闭智能补全（Tab 接受 / Esc 拒绝）' : '开启智能补全'}
          className={`inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium whitespace-nowrap transition ${
            inlineCompleteEnabled
              ? 'bg-violet-50 text-violet-700 hover:bg-violet-100'
              : 'bg-stone-50 text-stone-500 hover:bg-stone-100'
          }`}
        >
          <Sparkles size={13} />
          智能补全
          <span
            className={`ml-1 inline-flex h-3.5 w-6 items-center rounded-full transition ${
              inlineCompleteEnabled ? 'bg-violet-500 justify-end' : 'bg-stone-300 justify-start'
            }`}
          >
            <span className="h-2.5 w-2.5 rounded-full bg-white shadow mx-0.5" />
          </span>
        </button>
      </div>
    </header>
  );
}

interface RightAssistantProps {
  collapsed: boolean;
  onToggle: () => void;
  onOpenCharacterList: () => void;
  /** 图谱识别出角色后的回调，同步到设定面板 */
  onCharactersDiscovered?: (characters: GraphCharacter[]) => void;
  /** 大纲偏离检测所需的 props */
  storyId: number;
  storyTitle: string;
  storyDescription?: string;
  storyGenre?: string;
  storyEra?: string;
  getChapterContent: () => string;
  /** 一致性检查需要的当前章节 id 与标题（D1） */
  currentChapterId?: number | null;
  currentChapterTitle?: string;
  /** 当前章节所属卷 id（GraphStatusBar 的"构建当前卷"用） */
  currentVolumeId?: number | null;
  /** 章节总数（GraphStatusBar 全量构建风险提示用） */
  chaptersCount?: number;
  /**
   * 选区气泡按下「询问」时父级传入的引用：变化即触发右侧栏切到 chat tab，
   * 并把引用插入输入框上方的引用槽。capturedAt 用作去重键。
   */
  pendingAskQuote?: ChatQuote | null;
  /** 父级清空 pending 的回调（消费完毕） */
  onAskQuoteConsumed?: () => void;
}

export function RightAssistant({
  collapsed,
  onToggle,
  onOpenCharacterList,
  onCharactersDiscovered,
  storyId,
  storyTitle,
  storyDescription,
  storyGenre,
  storyEra,
  getChapterContent,
  currentChapterId,
  currentChapterTitle,
  currentVolumeId,
  chaptersCount,
  pendingAskQuote,
  onAskQuoteConsumed,
}: RightAssistantProps) {
  const [activeTab, setActiveTab] = useState<AssistantTab>('analysis');
  /** 当前激活的分析子面板：null=分析卡片网格，其他=具体面板 */
  const [activePanel, setActivePanel] = useState<string | null>(null);
  /** 设定面板的实体数据，由图谱构建完成时推送填充 */
  const [entities, setEntities] = useState<Record<string, GraphCharacter[]>>({});
  const [showGraph, setShowGraph] = useState(false);

  // pendingAskQuote 出现时自动切到 chat tab。
  // 用 useEffect + capturedAt 作 key，避免 quote 引用变化时反复切换、也避免在 render 阶段 setState。
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (pendingAskQuote) setActiveTab('chat');
  }, [pendingAskQuote?.capturedAt]);

  const fetchEntities = useCallback(async () => {
    try {
      const data = await listGraphEntities(storyId);
      setEntities(data);
    } catch { /* 图谱不可用 */ }
  }, [storyId]);

  /** 图谱构建完成时自动拉取所有实体（角色/伏笔/势力/地点/物品） */
  const handleGraphBuilt = useCallback(() => {
    fetchEntities();
  }, [fetchEntities]);

  if (collapsed) {
    return (
      <aside className="hidden xl:flex w-10 shrink-0 h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col items-center py-2 gap-1.5">
        <button
          onClick={onToggle}
          title="展开 AI 助手"
          className="w-8 h-8 rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-900 flex items-center justify-center transition shrink-0"
        >
          <PanelRightOpen size={15} />
        </button>
      </aside>
    );
  }

  return (
    <aside className="hidden xl:flex w-full h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden">
      <div className="px-4 pt-3 border-b border-stone-100 shrink-0">
        <div className="flex items-start justify-between">
          <div>
            <div className="text-sm font-semibold text-stone-900">AI 助手</div>
            <div className="text-[10px] text-stone-400 -mt-0.5">实时分析当前章节</div>
          </div>
          <button
            onClick={onToggle}
            title="收起 AI 助手"
            className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0"
          >
            <PanelRightClose size={14} />
          </button>
        </div>
        <div className="mt-3 mb-3 flex gap-1 rounded-full bg-stone-100 p-1">
          {ASSISTANT_TABS.map((tab) => {
            const selected = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                onClick={() => setActiveTab(tab.key)}
                className={`h-7 flex-1 rounded-full text-xs font-medium transition ${
                  selected ? 'bg-white text-stone-900 shadow-sm' : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>
      <div className="flex-1 overflow-y-auto px-4 py-4">
        {/* 子面板 */}
        {activePanel === 'outline_deviation' ? (
          <div className="-mx-4 -mt-4">
            <SubPanelHeader title="大纲偏离度" onBack={() => setActivePanel(null)} />
            <OutlineDeviationPanel
              storyId={storyId}
              storyTitle={storyTitle}
              storyDescription={storyDescription}
              storyGenre={storyGenre}
              storyEra={storyEra}
              getChapterContent={getChapterContent}
            />
          </div>
        ) : activePanel === 'timeline' ? (
          <div className="-mx-4 -mt-4">
            <SubPanelHeader title="时间线" onBack={() => setActivePanel(null)} />
            <TimelinePanel storyId={storyId} />
          </div>
        ) : activePanel === 'mindmap' ? (
          <div className="-mx-4 -mt-4">
            <SubPanelHeader title="情节脑图" onBack={() => setActivePanel(null)} />
            <MindMapPanel storyId={storyId} />
          </div>
        ) : activePanel === 'prediction' ? (
          <div className="-mx-4 -mt-4 px-4 py-3">
            <SubPanelHeader title="走向预测" onBack={() => setActivePanel(null)} />
            <PredictionPanel
              storyId={storyId}
              onCharactersDiscovered={onCharactersDiscovered}
              onGraphBuilt={handleGraphBuilt}
              onGoToSettings={() => setActiveTab('settings')}
            />
          </div>
        ) : activePanel === 'simulation' ? (
          <div className="-mx-4 -mt-4 px-4 py-3">
            <SubPanelHeader title="角色推演" onBack={() => setActivePanel(null)} />
            <SimulationPanel storyId={storyId} chapterContent={getChapterContent()} />
          </div>
        ) : activePanel === 'interview' ? (
          <div className="-mx-4 -mt-4 px-4 py-3">
            <SubPanelHeader title="角色访谈" onBack={() => setActivePanel(null)} />
            <InterviewPanel storyId={storyId} chapterContent={getChapterContent()} />
          </div>
        ) : activePanel === 'foreshadowing' ? (
          <div className="-mx-4 -mt-4 px-4 py-3">
            <SubPanelHeader title="伏笔追踪" onBack={() => setActivePanel(null)} />
            <ForeshadowingPanel storyId={storyId} />
          </div>
        ) : activePanel === 'consistency' ? (
          currentChapterId ? (
            <ConsistencyPanel
              chapterId={currentChapterId}
              chapterTitle={currentChapterTitle}
            />
          ) : (
            <div className="-mx-4 -mt-4 px-4 py-3">
              <SubPanelHeader title="一致性检查" onBack={() => setActivePanel(null)} />
              <div className="text-xs text-stone-400 px-2 py-4 text-center">
                先打开任一章节再使用
              </div>
            </div>
          )
        ) : activeTab === 'chat' ? (
          <AssistantChatPanel
            storyId={storyId}
            pendingQuote={pendingAskQuote ?? null}
            onQuoteConsumed={onAskQuoteConsumed}
            getChapterContent={getChapterContent}
          />
        ) : activeTab === 'settings' ? (
          <AssistantSettingsPanel
            onOpenCharacterList={onOpenCharacterList}
            storyId={storyId}
            entities={entities}
            onRefresh={fetchEntities}
            currentChapterId={currentChapterId}
            currentVolumeId={currentVolumeId}
            chaptersCount={chaptersCount}
            onGraphBuilt={fetchEntities}
          />
        ) : (
          <AssistantAnalysisPanel onCardClick={(key) => setActivePanel(key)} />
        )}
      </div>
      <div className="px-4 py-3 border-t border-stone-100 shrink-0 flex gap-2">
        <button
          onClick={() => setShowGraph(true)}
          className="flex-1 h-9 rounded-full border border-stone-200 text-xs font-medium text-stone-600 hover:bg-stone-50 transition flex items-center justify-center gap-1.5"
        >
          <Network size={14} /> 知识图谱
        </button>
        <button
          disabled
          className="flex-1 h-9 rounded-full bg-stone-900 text-xs font-medium text-white opacity-40 cursor-not-allowed"
          title="即将开放"
        >
          添加写作笔记
        </button>
      </div>
      <GraphOverlay storyId={storyId} open={showGraph} onClose={() => setShowGraph(false)} />
    </aside>
  );
}

/** 子面板返回头部 */
function SubPanelHeader({ title, onBack }: { title: string; onBack: () => void }) {
  return (
    <div className="flex items-center gap-2 px-4 py-2 border-b border-stone-100">
      <button
        onClick={onBack}
        className="w-7 h-7 rounded-lg hover:bg-stone-100 flex items-center justify-center transition text-stone-500"
      >
        <ArrowLeft size={14} />
      </button>
      <span className="text-xs font-semibold text-stone-700">{title}</span>
    </div>
  );
}

function AssistantAnalysisPanel({ onCardClick }: { onCardClick: (key: string) => void }) {
  return (
    <>
      <div className="grid grid-cols-3 gap-2">
        {ASSISTANT_STUDIO_ITEMS.map((item) => (
          <AssistantStudioCard
            key={item.title}
            item={item}
            onClick={() => {
              const keyMap: Record<string, string> = {
                '一致性检查': 'consistency',
                '走向预测': 'prediction',
                '角色推演': 'simulation',
                '角色访谈': 'interview',
                '伏笔追踪': 'foreshadowing',
                '大纲偏离度': 'outline_deviation',
                '时间线': 'timeline',
                '情节脑图': 'mindmap',
              };
              const key = keyMap[item.title];
              if (key) onCardClick(key);
            }}
          />
        ))}
      </div>
      <div className="mt-5 h-px bg-stone-100" />
      <div className="min-h-[280px] flex flex-col items-center justify-center px-4 text-center text-stone-500">
        <Sparkles size={24} className="mb-3 text-stone-400" />
        <div className="text-sm font-semibold text-stone-800">AI 分析结果会保存在这里</div>
        <p className="mt-2 text-xs leading-relaxed">点击卡片可生成关系图、大纲偏离度、时间线和情节脑图。</p>
      </div>
    </>
  );
}

function AssistantSettingsPanel({
  onOpenCharacterList,
  storyId,
  entities,
  onRefresh,
  currentChapterId,
  currentVolumeId,
  chaptersCount,
  onGraphBuilt,
}: {
  onOpenCharacterList: () => void;
  storyId: number;
  entities: Record<string, GraphCharacter[]>;
  onRefresh: () => void;
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  chaptersCount?: number;
  onGraphBuilt?: () => void;
}) {
  const [expandedType, setExpandedType] = useState<string | null>(null);

  // 展开/折叠实体类型
  const handleExpand = (type: string) => {
    if (type === '角色') {
      onOpenCharacterList();
      return;
    }
    setExpandedType((prev) => (prev === type ? null : type));
  };

  const typeToKey: Record<string, string> = {
    '角色': 'Character',
    '背景': 'Foreshadowing',
    '势力': 'Faction',
    '地点': 'Location',
    '物品': 'Item',
  };

  return (
    <div className="space-y-2">
      {/* 图谱状态条：设定是图谱的产物，构建入口放这里因果关系最清晰（E2） */}
      <GraphStatusBar
        storyId={storyId}
        currentChapterId={currentChapterId}
        currentVolumeId={currentVolumeId}
        chaptersCount={chaptersCount}
        onGraphBuilt={onGraphBuilt}
      />
      <div className="flex items-center justify-between px-1 pb-3">
        <div className="text-xl font-bold text-stone-900">设定</div>
        <button
          onClick={onRefresh}
          className="flex h-8 w-8 items-center justify-center rounded-full text-stone-600 hover:bg-stone-100 transition"
          title="从图谱刷新设定数据"
        >
          <Plus size={19} />
        </button>
      </div>
      <div className="space-y-2">
        {ASSISTANT_SETTING_ITEMS.map((item) => {
          const key = typeToKey[item.title] || '';
          const count = entities[key]?.length || 0;
          const isExpanded = expandedType === item.title;
          return (
            <div key={item.title}>
              <AssistantSettingRow
                item={item}
                count={count}
                onClick={() => handleExpand(item.title)}
              />
              {isExpanded && entities[key] && (
                <div className="ml-4 mt-1 mb-2 space-y-1">
                  {entities[key].length === 0 ? (
                    <p className="text-[10px] text-stone-400 py-2">暂无数据，构建图谱后自动识别</p>
                  ) : (
                    entities[key].map((entity) => (
                      <div
                        key={entity.uuid || entity.name}
                        className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-stone-50 text-xs"
                      >
                        <span className="font-medium text-stone-800">{entity.name}</span>
                        {entity.summary && (
                          <span className="text-stone-400 truncate flex-1 text-right text-[10px]">
                            {entity.summary.length > 20 ? entity.summary.slice(0, 20) + '…' : entity.summary}
                          </span>
                        )}
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function AssistantSettingRow({
  item,
  count,
  onClick,
}: {
  item: AssistantSettingItem;
  count: number;
  onClick: () => void;
}) {
  const Icon = item.icon;

  return (
    <button
      type="button"
      onClick={onClick}
      className="flex h-16 w-full items-center rounded-xl bg-white px-3 text-left transition hover:bg-stone-50"
    >
      <Icon size={21} className="shrink-0 text-stone-700" />
      <span className="ml-3 text-base font-bold text-stone-900">{item.title}</span>
      {count > 0 && (
        <span className="ml-2 inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold text-emerald-700">
          {count}
        </span>
      )}
      <span className="ml-auto flex h-8 w-8 items-center justify-center rounded-full text-stone-600">
        <Plus size={18} />
      </span>
      <span className="ml-1 flex h-8 w-8 items-center justify-center rounded-full text-stone-600">
        <ChevronRight size={18} />
      </span>
    </button>
  );
}

function AssistantStudioCard({
  item,
  onClick,
}: {
  item: AssistantStudioItem;
  onClick?: () => void;
}) {
  const Icon = item.icon;
  // 大纲偏离度、时间线、情节脑图已激活，人物关系图仍 disabled
  const activeTitles = ['走向预测', '角色推演', '角色访谈', '伏笔追踪', '大纲偏离度', '时间线', '情节脑图'];
  const isActive = activeTitles.includes(item.title);
  return (
    <button
      disabled={!isActive}
      onClick={isActive ? onClick : undefined}
      title={item.description}
      className={`group relative min-h-[74px] rounded-2xl px-3 py-3 text-left transition ${
        isActive
          ? 'hover:shadow-md hover:scale-[1.02] cursor-pointer opacity-100'
          : 'opacity-80 cursor-not-allowed'
      } ${item.cardClassName}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <Icon size={15} className={`mb-2 ${item.iconClassName}`} />
          <div className="flex items-center gap-1.5">
            <span className="truncate text-xs font-semibold">{item.title}</span>
            {item.badge && (
              <span className="rounded bg-stone-900 px-1.5 py-0.5 text-[8px] font-bold text-white">{item.badge}</span>
            )}
          </div>
        </div>
        <span className="mt-2 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/45 text-current">
          <ChevronRight size={16} />
        </span>
      </div>
    </button>
  );
}
