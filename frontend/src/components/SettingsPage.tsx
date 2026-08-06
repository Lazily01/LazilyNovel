/**
 * 「设定」独立页面 — 从写作页右侧栏拆出。
 *
 * 产品决策：AI 对话 / 设定 是两种性质不同的东西（对话 vs 管理），
 * 参考市面 Agent（ChatGPT/Claude）惯例，设定拆成独立页面：
 * - 右侧栏只保留 AI 对话 + 分析（高频、沉浸）
 * - 本页承载：同步记忆（GraphStatusBar）+ 角色/伏笔/事件列表 + 关系网络
 */
import { useCallback, useEffect, useState } from 'react';
import { BookOpenText, ChevronRight, Library, Plus, Network } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';
import GraphOverlay from './GraphOverlay';
import GraphStatusBar from './writePage/GraphStatusBar';
import { ASSISTANT_SETTING_ITEMS, type AssistantSettingItem } from './writePage/types';
import {
  listGraphEntities,
  listGraphRelationships,
  type GraphCharacter,
  type GraphRelationship,
} from '../lib/api/stories';
import type { Story } from '../api';

interface Props {
  story: Story | null;
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  chaptersCount?: number;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
  /** 返回写作页（右上角快捷入口） */
  onGoWrite?: () => void;
}

const TYPE_TO_KEY: Record<string, string> = {
  '角色': 'Character',
  '背景': 'Foreshadowing',
  '势力': 'Faction',
  '地点': 'Location',
  '物品': 'Item',
  '事件': 'Event',
};

export default function SettingsPage({
  story,
  currentChapterId,
  currentVolumeId,
  chaptersCount,
  onNavigate,
  onOpenApiKey,
  onGoWrite,
}: Props) {
  const [entities, setEntities] = useState<Record<string, GraphCharacter[]>>({});
  const [relationships, setRelationships] = useState<GraphRelationship[]>([]);
  const [relOpen, setRelOpen] = useState(false);
  const [expandedType, setExpandedType] = useState<string | null>(null);
  const [showGraph, setShowGraph] = useState(false);

  const fetchEntities = useCallback(async () => {
    if (!story) return;
    try {
      const [ent, rel] = await Promise.all([
        listGraphEntities(story.id),
        listGraphRelationships(story.id),
      ]);
      setEntities(ent);
      setRelationships(rel.relationships ?? []);
    } catch {
      /* 图谱不可用 */
    }
  }, [story]);

  useEffect(() => {
    setExpandedType(null);
    setEntities({});
    void fetchEntities();
  }, [fetchEntities]);

  return (
    <div className="h-screen flex flex-col md:flex-row bg-[#f6f4ff] text-stone-800 gap-3 p-3">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-h-0 min-w-0 rounded-2xl bg-white border border-stone-200/80 shadow-sm overflow-hidden flex flex-col">
        <header className="h-16 px-6 border-b border-stone-100 flex items-center gap-3 shrink-0">
          <BookOpenText size={18} className="text-emerald-600" />
          <div className="min-w-0">
            <h1 className="text-base font-bold text-stone-900 truncate">
              {story ? `${story.title} · 设定` : '设定'}
            </h1>
            <p className="text-[11px] text-stone-400 mt-0.5">
              作品记忆 = 从正文整理出的角色 / 伏笔 / 事件，AI 对话与预测都基于它
            </p>
          </div>
          {onGoWrite && story && (
            <button
              onClick={onGoWrite}
              className="ml-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-emerald-700 bg-emerald-50 hover:bg-emerald-100 transition shrink-0"
            >
              回到写作 <ChevronRight size={12} />
            </button>
          )}
        </header>

        <div className="flex-1 overflow-y-auto px-6 py-6">
          {!story ? (
            <div className="h-full flex flex-col items-center justify-center text-stone-400 gap-2">
              <Library size={28} className="opacity-50" />
              <p className="text-sm">请先在「作品」页选择一部作品</p>
              <button
                onClick={() => onNavigate('home')}
                className="mt-2 px-4 py-2 rounded-lg text-xs font-medium bg-emerald-500 text-white hover:bg-emerald-600 transition"
              >
                去选择作品
              </button>
            </div>
          ) : (
            <div className="max-w-2xl mx-auto space-y-3">
              {/* 图谱状态条：同步记忆入口 */}
              <GraphStatusBar
                storyId={story.id}
                currentChapterId={currentChapterId}
                currentVolumeId={currentVolumeId}
                chaptersCount={chaptersCount}
                onGraphBuilt={fetchEntities}
                onOpenGraph={() => setShowGraph(true)}
              />

              <div className="flex items-center justify-between px-1 pb-1">
                <div className="text-sm font-semibold text-stone-700">已整理的设定</div>
                <button
                  onClick={fetchEntities}
                  className="flex h-8 w-8 items-center justify-center rounded-full text-stone-600 hover:bg-stone-100 transition"
                  title="从作品记忆刷新设定"
                >
                  <Plus size={19} />
                </button>
              </div>

              <div className="space-y-2">
                {ASSISTANT_SETTING_ITEMS.map((item) => {
                  const key = TYPE_TO_KEY[item.title] || '';
                  const count = entities[key]?.length || 0;
                  const isExpanded = expandedType === item.title;
                  return (
                    <div key={item.title}>
                      <SettingRow
                        item={item}
                        count={count}
                        onClick={() =>
                          setExpandedType((prev) => (prev === item.title ? null : item.title))
                        }
                      />
                      {isExpanded && (
                        <div className="ml-4 mt-1 mb-2 space-y-1">
                          {count === 0 ? (
                            <p className="text-[10px] text-stone-400 py-2">
                              暂无数据，同步作品记忆后自动整理
                            </p>
                          ) : (
                            entities[key].map((entity) => (
                              <div
                                key={entity.uuid || entity.name}
                                className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-stone-50 text-xs"
                              >
                                <span className="font-medium text-stone-800">{entity.name}</span>
                                {entity.summary && (
                                  <span className="text-stone-400 truncate flex-1 text-right text-[10px]">
                                    {entity.summary.length > 20
                                      ? entity.summary.slice(0, 20) + '…'
                                      : entity.summary}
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

                {/* 关系列表：图谱的核心价值（谁和谁敌对/师徒/从属） */}
                <button
                  type="button"
                  onClick={() => setRelOpen((v) => !v)}
                  className="flex h-16 w-full items-center rounded-xl bg-white border border-stone-100 px-3 text-left transition hover:bg-stone-50"
                >
                  <Network size={21} className="shrink-0 text-stone-700" />
                  <span className="ml-3 text-base font-bold text-stone-900">关系</span>
                  {relationships.length > 0 && (
                    <span className="ml-2 inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold text-emerald-700">
                      {relationships.length}
                    </span>
                  )}
                  <span className="ml-auto flex h-8 w-8 items-center justify-center rounded-full text-stone-600">
                    <ChevronRight size={18} className={relOpen ? 'rotate-90 transition' : 'transition'} />
                  </span>
                </button>
                {relOpen && (
                  <div className="ml-4 mt-1 mb-2 space-y-1">
                    {relationships.length === 0 ? (
                      <p className="text-[10px] text-stone-400 py-2">
                        暂无关系，同步作品记忆后自动整理
                      </p>
                    ) : (
                      relationships.map((rel, i) => (
                        <div
                          key={i}
                          className="flex items-start gap-2 px-2.5 py-1.5 rounded-lg bg-stone-50 text-xs"
                        >
                          <span className="font-medium text-stone-800 shrink-0">
                            {rel.source} → {rel.target}
                          </span>
                          <span className="shrink-0 rounded bg-emerald-100 px-1.5 py-px text-[10px] font-semibold text-emerald-700">
                            {rel.relation_type}
                          </span>
                          <span className="text-stone-400 truncate flex-1 text-right text-[10px]">
                            {rel.fact || rel.description || ''}
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </main>

      {story && <GraphOverlay storyId={story.id} open={showGraph} onClose={() => setShowGraph(false)} />}
    </div>
  );
}

function SettingRow({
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
      className="flex h-16 w-full items-center rounded-xl bg-white border border-stone-100 px-3 text-left transition hover:bg-stone-50"
    >
      <Icon size={21} className="shrink-0 text-stone-700" />
      <span className="ml-3 text-base font-bold text-stone-900">{item.title}</span>
      {count > 0 && (
        <span className="ml-2 inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold text-emerald-700">
          {count}
        </span>
      )}
      <span className="ml-auto flex h-8 w-8 items-center justify-center rounded-full text-stone-600">
        <Plus size={18} className={count > 0 ? '' : 'opacity-40'} />
      </span>
      <span className="ml-1 flex h-8 w-8 items-center justify-center rounded-full text-stone-600">
        <ChevronRight size={18} />
      </span>
    </button>
  );
}
