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
 *   AssistantAnalysisPanel → ConsistencyPanel / OutlineDeviationPanel / TimelinePanel / MindMapPanel / GraphOverlay
 *   AssistantSettingsPanel → AssistantSettingRow
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  ChevronRight,
  Loader2,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  ScanSearch,
  ShieldCheck,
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
  type AssistantTab,
} from './types';
import type { GraphCharacter } from '../../lib/api/stories';
import { consistencyCheck, listAnalysisResults, listGraphEntities, type AnalysisResult } from '../../lib/api/stories';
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

/** 实时分析开关的 localStorage key（默认关，避免自动烧 token） */
const LS_AUTO_ANALYZE = 'lazilynovel.autoAnalyze';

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
  /** 修稿替换编辑器文本 */
  onReplaceSentence?: (original: string, suggestion: string) => void;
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
  onReplaceSentence,
}: RightAssistantProps) {
  const [activeTab, setActiveTab] = useState<AssistantTab>('chat');
  /** 当前激活的分析子面板：null=分析卡片网格，其他=具体面板 */
  const [activePanel, setActivePanel] = useState<string | null>(null);
  /** 设定面板的实体数据，由图谱构建完成时推送填充 */
  const [entities, setEntities] = useState<Record<string, GraphCharacter[]>>({});
  const [showGraph, setShowGraph] = useState(false);

  // ── 实时分析开关（localStorage 持久化，默认关） ──
  const [autoAnalyze, setAutoAnalyze] = useState<boolean>(() => {
    try { return localStorage.getItem(LS_AUTO_ANALYZE) === '1'; } catch { return false; }
  });
  const autoAnalyzeRef = useRef(autoAnalyze);
  autoAnalyzeRef.current = autoAnalyze;
  const lastAutoAnalyzedChapterRef = useRef<number | null>(null);

  // ── 最近分析结果（右侧栏「分析结果」区） ──
  const [latestResults, setLatestResults] = useState<AnalysisResult[]>([]);
  const [autoChecking, setAutoChecking] = useState(false);

  const toggleAutoAnalyze = useCallback(() => {
    setAutoAnalyze((v) => {
      const next = !v;
      try { localStorage.setItem(LS_AUTO_ANALYZE, next ? '1' : '0'); } catch { /* ignore */ }
      return next;
    });
  }, []);

  /** 拉取最近分析结果列表 */
  const refreshResults = useCallback(async () => {
    try {
      const data = await listAnalysisResults(storyId, 8);
      setLatestResults(data.results ?? []);
    } catch { /* 图谱/后端不可用时静默 */ }
  }, [storyId]);

  // 首次挂载 + 图谱构建后刷新结果
  useEffect(() => {
    void refreshResults();
  }, [refreshResults]);

  /** 切换章节时：若实时分析开启且本章节尚未自动分析过，自动跑一次一致性检查 */
  useEffect(() => {
    if (!autoAnalyzeRef.current) return;
    if (!currentChapterId) return;
    if (lastAutoAnalyzedChapterRef.current === currentChapterId) return;
    lastAutoAnalyzedChapterRef.current = currentChapterId;
    const timer = window.setTimeout(async () => {
      setAutoChecking(true);
      try {
        await consistencyCheck(currentChapterId);
        await refreshResults();
      } catch { /* 未配置模型 / 后端不可用：静默，不打断写作 */ }
      finally {
        setAutoChecking(false);
      }
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [currentChapterId, refreshResults]);

  // pendingAskQuote 出现时自动切到 chat tab。
  // 用 useEffect + capturedAt 作 key，避免 quote 引用变化时反复切换、也避免在 render 阶段 setState。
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
          <div className="flex items-center gap-1">
            {/* 实时分析开关：开启后切换章节自动跑一致性检查 */}
            <button
              type="button"
              onClick={toggleAutoAnalyze}
              title={autoAnalyze ? '实时分析已开启：切换章节后自动检查一致性' : '实时分析已关闭：需要时手动点卡片检查'}
              className={`flex h-6 items-center gap-1 rounded-full px-2 text-[10px] font-medium transition ${
                autoAnalyze ? 'bg-violet-100 text-violet-700' : 'bg-stone-100 text-stone-400 hover:text-stone-600'
              }`}
            >
              <span
                className={`inline-flex h-3 w-5 items-center rounded-full transition ${
                  autoAnalyze ? 'bg-violet-500 justify-end' : 'bg-stone-300 justify-start'
                }`}
              >
                <span className="h-2 w-2 rounded-full bg-white shadow mx-0.5" />
              </span>
              实时
              {autoChecking && <Loader2 size={10} className="animate-spin" />}
            </button>
            <button
              onClick={onToggle}
              title="收起 AI 助手"
              className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0"
            >
              <PanelRightClose size={14} />
            </button>
          </div>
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
              onReplaceSentence={onReplaceSentence}
            />
          ) : (
            <div className="-mx-4 -mt-4 px-4 py-3">
              <SubPanelHeader title="一致性检查" onBack={() => setActivePanel(null)} />
              <div className="text-xs text-stone-400 px-2 py-4 text-center">
                先打开任一章节再使用
              </div>
            </div>
          )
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
            onOpenGraph={() => setShowGraph(true)}
          />
        ) : (
          <AssistantAnalysisPanel
            onCardClick={(key) => setActivePanel(key)}
            onOpenGraph={() => setShowGraph(true)}
            latestResults={latestResults}
            onRefreshResults={refreshResults}
          />
        )}
        {/* AI 对话始终挂载（隐藏而非卸载）：切 tab / 切换章节时不中断进行中的流式回复 */}
        <div className={activeTab === 'chat' ? '' : 'hidden'}>
          <AssistantChatPanel
            storyId={storyId}
            pendingQuote={pendingAskQuote ?? null}
            onQuoteConsumed={onAskQuoteConsumed}
            getChapterContent={getChapterContent}
          />
        </div>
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

function AssistantAnalysisPanel({
  onCardClick,
  onOpenGraph,
  latestResults,
  onRefreshResults,
}: {
  onCardClick: (key: string) => void;
  onOpenGraph: () => void;
  latestResults: AnalysisResult[];
  onRefreshResults: () => void;
}) {
  // 一致性检查是核心写作流程（写完一章立刻查），置顶展示；
  // 其余能力（含关系网络）以卡片网格平铺。
  const consistencyItem = ASSISTANT_STUDIO_ITEMS.find((i) => i.title === '一致性检查');
  const otherItems = ASSISTANT_STUDIO_ITEMS.filter((i) => i.title !== '一致性检查');

  return (
    <>
      {/* 核心：一致性检查，独立大卡片置顶 */}
      {consistencyItem && (
        <button
          type="button"
          onClick={() => onCardClick('consistency')}
          title={consistencyItem.description}
          className="group mb-3 w-full rounded-2xl border border-emerald-200/80 bg-emerald-50/80 px-4 py-3 text-left transition hover:shadow-md hover:border-emerald-300"
        >
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <ShieldCheck size={22} className="shrink-0 text-emerald-600" />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="text-sm font-bold text-emerald-900">{consistencyItem.title}</span>
                  <span className="rounded-full bg-emerald-600 px-2 py-0.5 text-[9px] font-bold text-white">
                    {consistencyItem.badge}
                  </span>
                </div>
                <div className="mt-0.5 text-[11px] text-emerald-700/70 leading-snug">
                  写完一章立刻查：对照作品记忆找出冲突句
                </div>
              </div>
            </div>
            <ChevronRight size={18} className="shrink-0 text-emerald-400 transition group-hover:translate-x-0.5" />
          </div>
        </button>
      )}

      {/* 其余分析能力卡片网格 */}
      <div className="grid grid-cols-3 gap-2">
        {otherItems.map((item) => {
          const Icon = item.icon;
          const keyMap: Record<string, string> = {
            '伏笔追踪': 'foreshadowing',
            '大纲偏离度': 'outline_deviation',
            '时间线': 'timeline',
            '情节脑图': 'mindmap',
          };
          const isGraph = item.title === '关系网络';
          const key = keyMap[item.title];
          const onClick = isGraph ? onOpenGraph : (key ? () => onCardClick(key) : undefined);
          return (
            <button
              key={item.title}
              type="button"
              onClick={onClick}
              disabled={!onClick}
              title={item.description}
              className={`group relative min-h-[74px] rounded-2xl px-3 py-3 text-left transition hover:shadow-md hover:scale-[1.02] ${item.cardClassName}`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <Icon size={15} className={`mb-2 ${item.iconClassName}`} />
                  <div className="flex items-center gap-1.5">
                    <span className="truncate text-xs font-semibold">{item.title}</span>
                    {item.badge && (
                      <span className="rounded bg-stone-900/70 px-1.5 py-0.5 text-[8px] font-bold text-white">
                        {item.badge}
                      </span>
                    )}
                  </div>
                </div>
                <span className="mt-2 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/45 text-current">
                  <ChevronRight size={16} />
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {/* 最近分析结果（真实数据，不再是空占位） */}
      <div className="mt-5 h-px bg-stone-100" />
      <div className="mt-3 flex items-center justify-between">
        <div className="text-xs font-semibold text-stone-700">最近分析结果</div>
        <button
          type="button"
          onClick={onRefreshResults}
          className="text-[10px] text-stone-400 hover:text-stone-600 transition"
        >
          刷新
        </button>
      </div>
      {latestResults.length === 0 ? (
        <div className="mt-2 flex flex-col items-center justify-center px-4 py-6 text-center text-stone-400">
          <Sparkles size={20} className="mb-2 opacity-60" />
          <div className="text-xs leading-relaxed">
            还没有分析记录。
            <br />
            点上方卡片生成结果，会保存在这里，随时可回溯。
          </div>
        </div>
      ) : (
        <div className="mt-2 space-y-1.5">
          {latestResults.map((r) => (
            <button
              key={r.id}
              type="button"
              onClick={() => r.analysis_type === 'consistency' && r.chapter_id ? onCardClick('consistency') : undefined}
              disabled={r.analysis_type !== 'consistency' || !r.chapter_id}
              className={`w-full rounded-xl border px-3 py-2 text-left transition ${
                r.analysis_type === 'consistency' && r.chapter_id
                  ? 'border-stone-200 bg-white hover:border-emerald-300 hover:bg-emerald-50/40'
                  : 'border-stone-100 bg-stone-50/60 opacity-80'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-semibold text-stone-800">
                  {r.analysis_type === 'consistency' ? '一致性检查' : r.analysis_type}
                  {r.chapter_title ? ` · ${r.chapter_title}` : ''}
                </span>
                <span className="shrink-0 text-[10px] text-stone-400">
                  {r.created_at ? r.created_at.slice(5, 16).replace('T', ' ') : ''}
                </span>
              </div>
              <div className="mt-0.5 truncate text-[11px] text-stone-500">{r.summary}</div>
            </button>
          ))}
        </div>
      )}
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
  onOpenGraph,
}: {
  onOpenCharacterList: () => void;
  storyId: number;
  entities: Record<string, GraphCharacter[]>;
  onRefresh: () => void;
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  chaptersCount?: number;
  onGraphBuilt?: () => void;
  onOpenGraph: () => void;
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
        onOpenGraph={onOpenGraph}
      />
      <div className="flex items-center justify-between px-1 pb-3">
        <div className="text-xl font-bold text-stone-900">设定</div>
        <button
          onClick={onRefresh}
          className="flex h-8 w-8 items-center justify-center rounded-full text-stone-600 hover:bg-stone-100 transition"
          title="从作品记忆刷新设定"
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
                    <p className="text-[10px] text-stone-400 py-2">暂无数据，同步作品记忆后自动整理</p>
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
