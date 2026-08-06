/**
 * 作品设定工作台：把图谱实体变成可以检索、浏览、核对的资料库。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpenText,
  ChevronRight,
  CircleHelp,
  Clock3,
  Library,
  MapPin,
  Network,
  RefreshCw,
  Search,
  UsersRound,
  X,
} from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';
import GraphOverlay from './GraphOverlay';
import GraphStatusBar from './writePage/GraphStatusBar';
import {
  getEntityDetail,
  listGraphEntities,
  listGraphRelationships,
  type EntityDetail,
  type GraphCharacter,
  type GraphRelationship,
} from '../lib/api/stories';
import { listStories, mangaThumbUrl, type Story } from '../api';

interface Props {
  story: Story | null;
  currentChapterId?: number | null;
  currentVolumeId?: number | null;
  chaptersCount?: number;
  onNavigate: (key: SidebarKey) => void;
  onOpenApiKey: () => void;
  onGoWrite?: () => void;
}

// key → 中文标题（动态本体生成的新类型没有映射时显示英文原名）
const KEY_TO_TITLE: Record<string, string> = {
  Character: '角色',
  Foreshadowing: '背景',
  Faction: '势力',
  Location: '地点',
  Item: '物品',
  Event: '事件',
  Other: '其他',
};

const KEY_TO_DESCRIPTION: Record<string, string> = {
  Character: '人物动机、性格和当前处境',
  Foreshadowing: '伏笔、悬念与未收束线索',
  Faction: '组织、阵营和共同目标',
  Location: '场景、空间和时代信息',
  Item: '关键道具和特殊物件',
  Event: '推动情节的关键节点',
  Other: '暂未归类但仍与正文相关的实体',
};

// 固定分类顺序（角色优先），动态类型追加在后面
const FIXED_TYPE_KEYS = ['Character', 'Faction', 'Location', 'Item', 'Foreshadowing', 'Event', 'Other'];

const TYPE_COLORS: Record<string, string> = {
  Character: '#0f766e',
  Foreshadowing: '#2563eb',
  Faction: '#b45309',
  Location: '#15803d',
  Item: '#be185d',
  Event: '#c2410c',
  Other: '#78716c',
};

const BOOK_COVERS = [
  { cover: '#23483f', accent: '#bbf7d0' },
  { cover: '#3e496f', accent: '#bfdbfe' },
  { cover: '#6b3c35', accent: '#fed7aa' },
  { cover: '#59436d', accent: '#e9d5ff' },
  { cover: '#3f542f', accent: '#d9f99d' },
  { cover: '#6b3a4d', accent: '#fbcfe8' },
];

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
  const [books, setBooks] = useState<Story[]>([]);
  const [booksLoading, setBooksLoading] = useState(true);
  const [booksError, setBooksError] = useState('');
  const [selectedStory, setSelectedStory] = useState<Story | null>(null);
  const [relationships, setRelationships] = useState<GraphRelationship[]>([]);
  const [relationshipSource, setRelationshipSource] = useState<'direct' | 'cooccurrence' | 'unavailable' | undefined>();
  const [activeType, setActiveType] = useState('Character');
  const [query, setQuery] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [showGraph, setShowGraph] = useState(false);
  const [graphFocus, setGraphFocus] = useState<string | null>(null);
  const [selectedEntity, setSelectedEntity] = useState<GraphCharacter | null>(null);
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const refreshBooks = useCallback(async () => {
    setBooksLoading(true);
    setBooksError('');
    try {
      const loaded = await listStories();
      setBooks(story && !loaded.some((item) => item.id === story.id) ? [story, ...loaded] : loaded);
    } catch {
      setBooks(story ? [story] : []);
      setBooksError('作品书架暂时无法读取，请确认后端已启动。');
    } finally {
      setBooksLoading(false);
    }
  }, [story]);

  useEffect(() => {
    void refreshBooks();
  }, [refreshBooks]);

  // 从写作页「去设定」进入时，story 已存在——自动选中当前书，
  // 避免停在书架层看到「0 项」（用户意图就是看当前书的设定）。
  useEffect(() => {
    if (story && !selectedStory) {
      setSelectedStory(story);
    }
  }, [story, selectedStory]);

  const fetchEntities = useCallback(async () => {
    if (!selectedStory) return;
    setRefreshing(true);
    setLoadError('');
    try {
      const [ent, rel] = await Promise.all([
        listGraphEntities(selectedStory.id),
        listGraphRelationships(selectedStory.id),
      ]);
      setEntities(ent);
      setRelationships(rel.relationships ?? []);
      setRelationshipSource(rel.source);
    } catch {
      setLoadError('作品记忆暂时无法读取，请确认后端和图谱服务已启动。');
    } finally {
      setRefreshing(false);
    }
  }, [selectedStory]);

  useEffect(() => {
    setActiveType('Character');
    setQuery('');
    setEntities({});
    setRelationships([]);
    setRelationshipSource(undefined);
    setSelectedEntity(null);
    setDetail(null);
    setGraphFocus(null);
    void fetchEntities();
  }, [fetchEntities]);

  const totalEntities = useMemo(
    () => Object.values(entities).reduce((total, list) => total + list.length, 0),
    [entities],
  );

  const visibleEntities = useMemo(() => {
    const list = entities[activeType] ?? [];
    const normalized = query.trim().toLocaleLowerCase();
    if (!normalized) return list;
    return list.filter((entity) =>
      `${entity.name} ${entity.summary}`.toLocaleLowerCase().includes(normalized),
    );
  }, [activeType, entities, query]);

  // 分类 tab：固定 7 类（始终显示）+ 图谱中实际存在的动态类型（有实体才显示）
  const categoryKeys = useMemo(() => {
    const dynamic = Object.keys(entities).filter(
      (key) => !FIXED_TYPE_KEYS.includes(key) && (entities[key]?.length ?? 0) > 0,
    );
    return [...FIXED_TYPE_KEYS, ...dynamic];
  }, [entities]);

  const activeTitle = KEY_TO_TITLE[activeType] ?? activeType;
  const activeDescription = KEY_TO_DESCRIPTION[activeType] ?? '动态本体生成的实体类型';

  const relationshipCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const relationship of relationships) {
      counts.set(relationship.source, (counts.get(relationship.source) ?? 0) + 1);
      counts.set(relationship.target, (counts.get(relationship.target) ?? 0) + 1);
    }
    return counts;
  }, [relationships]);

  const openEntity = useCallback(async (entity: GraphCharacter) => {
    setSelectedEntity(entity);
    setDetail(null);
    setDetailLoading(true);
    try {
      const result = await getEntityDetail(selectedStory?.id ?? 0, entity.name);
      setDetail(result);
    } catch {
      // 列表本身已有摘要，详情接口失败时仍然让作者能查看已有内容。
      setDetail({ entity, relationships: [], events: [], total_relationships: 0, total_events: 0 });
    } finally {
      setDetailLoading(false);
    }
  }, [selectedStory]);

  const closeDetail = () => {
    setSelectedEntity(null);
    setDetail(null);
  };

  const openStorySettings = (nextStory: Story) => {
    setSelectedStory(nextStory);
    setShowGraph(false);
    setGraphFocus(null);
  };

  const returnToBookshelf = () => {
    setSelectedStory(null);
    setShowGraph(false);
    setGraphFocus(null);
    setSelectedEntity(null);
    setDetail(null);
  };

  return (
    <div className="h-screen flex flex-col md:flex-row gap-3 bg-[#f4f7f3] p-3 text-stone-800">
      <Sidebar active="settings" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="flex-1 min-h-0 min-w-0 overflow-hidden rounded-2xl border border-stone-200/80 bg-[#fcfdfb] shadow-sm flex flex-col">
        <header className="flex min-h-16 shrink-0 items-center gap-3 border-b border-stone-200/70 px-4 sm:px-7">
          {selectedStory && (
            <button type="button" onClick={returnToBookshelf} className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-stone-500 transition hover:bg-stone-100 hover:text-stone-900" title="返回设定书架" aria-label="返回设定书架">
              <ArrowLeft size={17} />
            </button>
          )}
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-emerald-700">
            <BookOpenText size={18} />
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-base font-bold text-stone-900 sm:text-lg">
              {selectedStory ? `${selectedStory.title} · 设定资料` : '设定资料库'}
            </h1>
          </div>
          {selectedStory && (
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <button
                type="button"
                onClick={() => void fetchEntities()}
                disabled={refreshing}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-stone-600 transition hover:bg-stone-100 disabled:opacity-50"
                title="刷新作品记忆"
              >
                <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
                <span className="hidden sm:inline">刷新</span>
              </button>
              {onGoWrite && selectedStory.id === story?.id && (
                <button
                  type="button"
                  onClick={onGoWrite}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white transition hover:bg-emerald-700"
                >
                  回到写作 <ChevronRight size={13} />
                </button>
              )}
            </div>
          )}
        </header>

        <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-7 sm:py-7 lg:px-10">
          {!selectedStory ? (
            <SettingsBookshelf
              books={books}
              loading={booksLoading}
              error={booksError}
              onRefresh={() => void refreshBooks()}
              onSelect={openStorySettings}
              onGoHome={() => onNavigate('home')}
            />
          ) : (
            <div className="mx-auto max-w-7xl">
              <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
                <div>
                  <h2 className="text-2xl font-bold tracking-tight text-stone-900">人物与世界设定</h2>
                  <p className="mt-1.5 text-sm leading-6 text-stone-500">从角色刻画出发，沿着事件和关系核对故事是否一致。</p>
                </div>
                <div className="flex items-center gap-2">
                  <StatChip label="实体" value={totalEntities} />
                  <StatChip label="关联" value={relationships.length} />
                </div>
              </div>

              <GraphStatusBar
                storyId={selectedStory.id}
                currentChapterId={selectedStory.id === story?.id ? currentChapterId : null}
                currentVolumeId={selectedStory.id === story?.id ? currentVolumeId : null}
                chaptersCount={selectedStory.id === story?.id ? chaptersCount : undefined}
                onGraphBuilt={fetchEntities}
                onOpenGraph={() => {
                  setGraphFocus(null);
                  setShowGraph(true);
                }}
              />

              {loadError && (
                <div className="mb-5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {loadError}
                </div>
              )}

              <RelationshipOverview
                relationships={relationships}
                source={relationshipSource}
                onOpenGraph={() => {
                  setGraphFocus(null);
                  setShowGraph(true);
                }}
              />

              <section aria-labelledby="settings-index-title" className="mt-8 min-w-0">
                  <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
                    <div>
                      <h2 id="settings-index-title" className="text-lg font-bold text-stone-900">{activeTitle === '角色' ? '人物档案' : `${activeTitle}资料`}</h2>
                      <p className="mt-1 text-xs text-stone-400">{activeTitle === '角色' ? '每张档案保留人物动机、处境与叙事线索。' : activeDescription}</p>
                    </div>
                    <span className="text-[11px] tabular-nums text-stone-400">{visibleEntities.length} 项</span>
                  </div>

                  <div className="flex flex-wrap gap-1.5 border-y border-stone-200 py-3">
                    {categoryKeys.map((key) => {
                      const count = entities[key]?.length ?? 0;
                      const title = KEY_TO_TITLE[key] ?? key;
                      const isDynamic = !FIXED_TYPE_KEYS.includes(key);
                      return (
                        <button
                          key={key}
                          type="button"
                          onClick={() => setActiveType(key)}
                          title={isDynamic ? `动态本体类型：${key}` : (KEY_TO_DESCRIPTION[key] ?? '')}
                          className={`inline-flex h-8 items-center gap-1.5 rounded-full border px-3.5 text-left transition ${
                            activeType === key
                              ? 'border-emerald-700 bg-emerald-700 text-white shadow-sm'
                              : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300 hover:text-emerald-800'
                          }`}
                        >
                          <span style={{ color: activeType === key ? undefined : TYPE_COLORS[key] ?? '#57534e' }}>
                            <CircleHelp size={13} />
                          </span>
                          <span className="text-xs font-semibold">{title}</span>
                          <span className={`text-[10px] tabular-nums ${activeType === key ? 'text-emerald-100' : 'text-stone-400'}`}>{count}</span>
                        </button>
                      );
                    })}
                  </div>

                  <label className="mt-4 flex h-10 items-center gap-2 rounded-xl border border-stone-200 bg-white px-3 text-xs text-stone-400 shadow-sm transition focus-within:border-emerald-400 focus-within:ring-2 focus-within:ring-emerald-100">
                    <Search size={14} className="shrink-0" />
                    <input
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      placeholder={`搜索${activeTitle}名称或刻画`}
                      className="min-w-0 flex-1 bg-transparent text-sm text-stone-700 outline-none placeholder:text-stone-400"
                    />
                    {query && (
                      <button type="button" onClick={() => setQuery('')} className="text-stone-400 hover:text-stone-700" title="清空搜索">
                        <X size={14} />
                      </button>
                    )}
                  </label>

                  <div className={`mt-5 grid gap-4 ${activeType === 'Character' ? 'lg:grid-cols-2' : 'sm:grid-cols-2 xl:grid-cols-3'}`}>
                    {visibleEntities.length === 0 ? (
                      <div className="col-span-full flex flex-col items-center rounded-2xl border border-dashed border-stone-200 bg-stone-50/50 px-6 py-14 text-center">
                        <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-white text-stone-300 shadow-sm">
                          <UsersRound size={20} />
                        </span>
                        <p className="mt-3 text-sm font-semibold text-stone-600">
                          {query ? '没有匹配的设定' : `还没有${activeTitle}档案`}
                        </p>
                        <p className="mt-1 text-xs leading-5 text-stone-400">
                          {query ? '换个关键词试试。' : '同步作品记忆后，这里会出现整理好的内容。'}
                        </p>
                      </div>
                    ) : (
                      visibleEntities.map((entity) => (
                        <EntityButton
                          key={entity.uuid || entity.name}
                          entity={entity}
                          featured={activeType === 'Character'}
                          relationshipCount={relationshipCounts.get(entity.name) ?? 0}
                          onClick={() => void openEntity(entity)}
                        />
                      ))
                    )}
                  </div>
              </section>
            </div>
          )}
        </div>
      </main>

      {selectedStory && <GraphOverlay storyId={selectedStory.id} open={showGraph} initialFocus={graphFocus} onClose={() => setShowGraph(false)} />}
      <EntityDetailDrawer
        entity={selectedEntity}
        detail={detail}
        loading={detailLoading}
        onClose={closeDetail}
        onOpenGraph={(entityName) => {
          closeDetail();
          setGraphFocus(entityName);
          setShowGraph(true);
        }}
      />
    </div>
  );
}

function SettingsBookshelf({
  books,
  loading,
  error,
  onRefresh,
  onSelect,
  onGoHome,
}: {
  books: Story[];
  loading: boolean;
  error: string;
  onRefresh: () => void;
  onSelect: (story: Story) => void;
  onGoHome: () => void;
}) {
  return (
    <div className="mx-auto max-w-7xl">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-stone-200 pb-5">
        <div>
          <h2 className="text-xl font-bold text-stone-900">设定书架</h2>
          <p className="mt-1 text-sm text-stone-500">已整理的作品</p>
        </div>
        <button type="button" onClick={onRefresh} disabled={loading} className="flex h-8 w-8 items-center justify-center rounded-lg text-stone-500 transition hover:bg-stone-100 hover:text-stone-800 disabled:opacity-50" title="刷新书架" aria-label="刷新书架">
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>

      {error && <div className="mt-5 border-l-2 border-rose-400 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</div>}

      {loading ? (
        <div className="mt-6 grid items-start gap-5 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, index) => <div key={index} className="h-[292px] animate-pulse rounded-xl border border-stone-200 bg-stone-100" />)}
        </div>
      ) : books.length > 0 ? (
        <div className="mt-6 grid items-start gap-5 sm:grid-cols-2 xl:grid-cols-3">
          {books.map((book, index) => <SettingsBookCard key={book.id} story={book} index={index} onClick={() => onSelect(book)} />)}
        </div>
      ) : (
        <div className="flex min-h-[310px] flex-col items-center justify-center text-center text-stone-400">
          <Library size={30} className="text-stone-300" />
          <p className="mt-4 text-sm font-semibold text-stone-700">书架还是空的</p>
          <button type="button" onClick={onGoHome} className="mt-3 h-9 rounded-lg bg-emerald-700 px-3 text-xs font-semibold text-white transition hover:bg-emerald-800">去作品页</button>
        </div>
      )}
    </div>
  );
}

function SettingsBookCard({ story, index, onClick }: { story: Story; index: number; onClick: () => void }) {
  const palette = BOOK_COVERS[Math.abs(story.id) % BOOK_COVERS.length];
  const coverSrc = mangaThumbUrl(story.cover_image, 520);

  return (
    <motion.button
      type="button"
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: Math.min(index * 0.05, 0.2), ease: 'easeOut' }}
      onClick={onClick}
      className="group flex h-[292px] w-full items-start gap-4 overflow-hidden rounded-xl border border-stone-200 bg-white p-4 text-left shadow-sm transition hover:-translate-y-1 hover:border-emerald-400 hover:shadow-xl focus:outline-none focus:ring-2 focus:ring-emerald-300"
      aria-label={`打开${story.title}的设定资料`}
    >
      <span className="relative h-[260px] w-[112px] shrink-0 overflow-hidden rounded-lg shadow-md" style={{ backgroundColor: palette.cover }}>
        {coverSrc ? (
          <img src={coverSrc} alt="" className="absolute inset-0 h-full w-full object-cover" loading="lazy" decoding="async" />
        ) : (
          <>
            <span className="absolute inset-x-3 top-4 h-px opacity-70" style={{ backgroundColor: palette.accent }} />
            <span className="absolute inset-x-3 top-6 h-px opacity-35" style={{ backgroundColor: palette.accent }} />
            <span className="absolute inset-x-3 bottom-4 text-center text-4xl font-black" style={{ color: palette.accent }}>{story.title.slice(0, 1)}</span>
          </>
        )}
        <span className="absolute inset-x-0 bottom-0 h-1" style={{ backgroundColor: palette.accent }} />
      </span>
      <span className="flex h-full min-w-0 flex-1 flex-col py-1">
        <span className="flex items-start gap-2">
          <span className="min-w-0 flex-1">
            <span className="block line-clamp-2 text-base font-bold leading-6 text-stone-900">{story.title}</span>
            <span className="mt-1.5 flex flex-wrap gap-1.5 text-[10px] text-stone-400">
              <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.genre || '长篇小说'}</span>
              {story.era && <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.era}</span>}
            </span>
          </span>
          <ArrowUpRight size={16} className="mt-1 shrink-0 text-stone-300 transition group-hover:text-emerald-700" />
        </span>
        <span className="mt-4 block text-xs leading-5 text-stone-500 line-clamp-2">{story.description || '暂无作品简介。'}</span>
        <span className="mt-auto flex items-center justify-between border-t border-stone-100 pt-3 text-[11px] font-semibold text-emerald-700">
          <span>设定资料</span>
          <ArrowUpRight size={14} className="text-stone-300 transition group-hover:text-emerald-700" />
        </span>
      </span>
    </motion.button>
  );
}

function StatChip({ label, value }: { label: string; value: number }) {
  return (
    <span className="inline-flex items-baseline gap-1.5 rounded-xl border border-stone-200/80 bg-white px-3 py-1.5 shadow-sm">
      <span className="text-base font-bold tabular-nums text-stone-900">{value}</span>
      <span className="text-[11px] text-stone-400">{label}</span>
    </span>
  );
}

function EntityButton({
  entity,
  featured,
  relationshipCount,
  onClick,
}: {
  entity: GraphCharacter;
  featured: boolean;
  relationshipCount: number;
  onClick: () => void;
}) {
  const attributes = entity.attributes ?? {};
  const role = firstAttribute(attributes, ['role_type', 'role', '身份', 'type']);
  const state = firstAttribute(attributes, ['current_state', 'status', '当前处境', '状态']);
  const arc = firstAttribute(attributes, ['motivation', 'behavior_tendency', 'personality', '动机', '性格']);
  const color = TYPE_COLORS[entity.labels?.[0] || 'Character'] ?? TYPE_COLORS.Character;

  return (
    <button
      type="button"
      onClick={onClick}
      className={`group min-w-0 border border-stone-200/80 bg-white text-left shadow-sm transition hover:-translate-y-0.5 hover:border-emerald-400 hover:shadow-lg ${featured ? 'min-h-[218px] rounded-2xl p-5' : 'rounded-xl p-4'}`}
    >
      <span className="flex min-w-0 items-start gap-3">
        <span
          className={`flex shrink-0 items-center justify-center text-white shadow-sm ${featured ? 'h-12 w-12 rounded-xl text-lg' : 'h-9 w-9 rounded-lg text-sm'}`}
          style={{ background: `linear-gradient(135deg, ${color}, ${color}cc)` }}
        >
          {entity.name.slice(0, 1)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-start gap-2">
            <span className="min-w-0 flex-1">
              <span className={`block truncate font-bold text-stone-900 ${featured ? 'text-base' : 'text-sm'}`}>{entity.name}</span>
              {role && <span className="mt-1 block truncate text-[11px] text-stone-400">{role}</span>}
            </span>
            <ArrowUpRight size={15} className="mt-0.5 shrink-0 text-stone-300 transition group-hover:text-emerald-600" />
          </span>
        </span>
      </span>
      {featured ? (
        <span className="mt-5 block space-y-3">
          <span className="block text-xs leading-6 text-stone-600 line-clamp-3">{entity.summary || '暂无人物刻画摘要，打开档案查看可用信息。'}</span>
          <span className="grid grid-cols-2 gap-3 border-t border-stone-100 pt-3 text-left">
            <span className="min-w-0">
              <span className="block text-[10px] font-semibold uppercase tracking-[0.1em] text-stone-400">当前处境</span>
              <span className="mt-1 block truncate text-[11px] text-stone-600">{state || '正文中待确认'}</span>
            </span>
            <span className="min-w-0">
              <span className="block text-[10px] font-semibold uppercase tracking-[0.1em] text-stone-400">人物驱动力</span>
              <span className="mt-1 block truncate text-[11px] text-stone-600">{arc || '打开档案查看'}</span>
            </span>
          </span>
          <span className="flex items-center gap-3 text-[10px] text-stone-400">
            <span>{relationshipCount} 条关系证据</span>
            <span className="h-3 w-px bg-stone-200" />
            <span>查看人物脉络</span>
          </span>
        </span>
      ) : (
        <span className="mt-3 block text-xs leading-5 text-stone-600 line-clamp-3">{entity.summary || '暂无摘要，打开详情查看可用信息。'}</span>
      )}
    </button>
  );
}

function RelationshipOverview({
  relationships,
  source,
  onOpenGraph,
}: {
  relationships: GraphRelationship[];
  source?: 'direct' | 'cooccurrence' | 'unavailable';
  onOpenGraph: () => void;
}) {
  return (
    <section className="border-y border-stone-200 py-4" aria-labelledby="relationship-overview-title">
      <div className="flex flex-wrap items-center gap-3">
        <div>
          <h2 id="relationship-overview-title" className="text-sm font-bold text-stone-900">关系脉络</h2>
          <p className="mt-1 text-xs text-stone-400">先从人物档案读故事，需要全貌时再打开网络。</p>
        </div>
        <button
          type="button"
          onClick={onOpenGraph}
          className="ml-auto inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-stone-900 px-3 text-xs font-semibold text-white transition hover:bg-emerald-800"
        >
          <Network size={13} /> 打开关系网络 <ArrowUpRight size={13} />
        </button>
      </div>
      {source === 'cooccurrence' && (
        <div className="mb-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-5 text-amber-800">
          当前图谱还没有明确的 AI 关系判断，下面先用“同章共现”帮助你校对关联。
        </div>
      )}
      <div className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {relationships.length === 0 ? (
          <div className="col-span-full flex flex-col items-center rounded-2xl border border-dashed border-stone-200 px-6 py-12 text-center">
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-stone-100 text-stone-400">
              <Network size={20} />
            </span>
            <p className="mt-3 text-sm font-semibold text-stone-600">还没有可展示的关系</p>
            <p className="mt-1 text-xs leading-5 text-stone-400">同步更多章节后，这里会出现实体关联。</p>
          </div>
        ) : (
          relationships.slice(0, 6).map((relationship, index) => (
            <button
              key={`${relationship.source}-${relationship.target}-${index}`}
              type="button"
              onClick={onOpenGraph}
              className="group flex min-w-0 items-center gap-2 rounded-xl border border-stone-200/80 bg-white px-3 py-2.5 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-md"
            >
              <span className="min-w-0 flex-1 truncate text-xs font-semibold text-stone-800">{relationship.source}</span>
              <span className="flex shrink-0 items-center gap-1.5">
                <EvidencePill mode={relationship.mode || (relationship.relation_type === '同章共现' ? 'cooccurrence' : 'direct')} />
                <span className="text-stone-300">→</span>
              </span>
              <span className="min-w-0 flex-1 truncate text-right text-xs font-semibold text-stone-800">{relationship.target}</span>
            </button>
          ))
        )}
      </div>
      {relationships.length > 8 && (
        <button type="button" onClick={onOpenGraph} className="mt-3 text-xs font-medium text-stone-500 hover:text-emerald-700">
          查看全部 {relationships.length} 条关联
        </button>
      )}
    </section>
  );
}

function EvidencePill({ mode }: { mode: 'direct' | 'cooccurrence' }) {
  return mode === 'direct'
    ? <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] text-emerald-700">明确</span>
    : <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[10px] text-stone-500">共现</span>;
}

function firstAttribute(attributes: Record<string, string>, keys: string[]) {
  for (const key of keys) {
    const value = attributes[key];
    if (value) return value;
  }
  return '';
}

function EntityDetailDrawer({
  entity,
  detail,
  loading,
  onClose,
  onOpenGraph,
}: {
  entity: GraphCharacter | null;
  detail: EntityDetail | null;
  loading: boolean;
  onClose: () => void;
  onOpenGraph: (entityName: string) => void;
}) {
  const entityType = entity?.labels?.find((label) => label !== 'Entity') || 'Entity';
  const isCharacter = entityType === 'Character';
  const attributes = detail?.entity?.attributes ?? entity?.attributes ?? {};
  const visibleAttributes = Object.entries(attributes).filter(([, value]) => value);
  return (
    <AnimatePresence>
      {entity && (
        <div className="fixed inset-0 z-[60] flex justify-end bg-stone-950/25 backdrop-blur-[2px]" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
          <motion.aside
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            transition={{ type: 'spring', stiffness: 360, damping: 34 }}
            className="flex h-full w-full max-w-[620px] flex-col bg-[#fcfdfb] shadow-2xl"
            aria-label={`${entity.name}详情`}
          >
            <header className="flex shrink-0 items-start gap-3 border-b border-stone-200 bg-white px-5 py-5 sm:px-7">
              <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-xl bg-emerald-700 text-xl font-bold text-white shadow-sm">
                {entity.name.slice(0, 1)}
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-emerald-700">{isCharacter ? 'Character dossier' : 'Story reference'}</p>
                <h2 className="mt-1 truncate text-xl font-bold text-stone-900">{entity.name}</h2>
                <p className="mt-1 text-[11px] text-stone-400">{isCharacter ? '人物档案与叙事轨迹' : '实体资料与正文关联'}</p>
              </div>
              <button type="button" onClick={onClose} className="flex h-8 w-8 items-center justify-center rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-700" title="关闭详情">
                <X size={17} />
              </button>
            </header>

            <div className="flex-1 overflow-y-auto px-5 py-6 sm:px-7">
              {loading ? (
                <div className="flex items-center gap-2 py-10 text-xs text-stone-400">
                  <RefreshCw size={14} className="animate-spin" /> 正在读取完整设定…
                </div>
              ) : (
                <>
                  <section>
                    <div className="flex items-center gap-2 text-xs font-semibold text-stone-700">
                      <BookOpenText size={14} className="text-emerald-600" /> {isCharacter ? '人物刻画' : '核心摘要'}
                    </div>
                    <p className="mt-3 whitespace-pre-wrap text-[15px] leading-8 text-stone-600">
                      {detail?.entity?.summary || entity.summary || '暂无完整刻画。'}
                    </p>
                  </section>

                  {visibleAttributes.length > 0 && (
                    <section className="mt-7 border-t border-stone-200 pt-5">
                      <h3 className="text-xs font-semibold text-stone-700">{isCharacter ? '人物设定' : '结构化信息'}</h3>
                      <dl className="mt-3 grid gap-x-6 gap-y-3 sm:grid-cols-2">
                        {visibleAttributes.map(([key, value]) => (
                          <div key={key} className="border-l-2 border-emerald-100 pl-3 text-xs leading-5">
                            <dt className="text-[10px] font-semibold uppercase tracking-[0.08em] text-stone-400">{formatAttributeName(key)}</dt>
                            <dd className="mt-0.5 text-stone-700">{String(value)}</dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                  )}

                  <section className="mt-6 border-t border-stone-200 pt-5">
                    <div className="flex items-center justify-between">
                      <h3 className="flex items-center gap-2 text-xs font-semibold text-stone-700"><UsersRound size={14} className="text-emerald-600" /> 关联关系</h3>
                      <span className="text-[10px] text-stone-400">{detail?.total_relationships ?? 0}</span>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {(detail?.relationships ?? []).length === 0 ? (
                        <p className="text-xs leading-5 text-stone-400">暂时没有直接关系。打开关系网络查看同章共现关联。</p>
                      ) : (
                        detail!.relationships.map((relationship, index) => (
                          <div key={`${relationship.target_name}-${index}`} className="max-w-full border-l-2 border-stone-200 py-1 pl-3 text-xs">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-stone-800">{relationship.target_name}</span>
                              {relationship.relation_type && <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[10px] text-stone-500">{relationship.relation_type}</span>}
                            </div>
                            {(relationship.fact || relationship.description) && <p className="mt-1 leading-5 text-stone-500 line-clamp-2">{relationship.fact || relationship.description}</p>}
                          </div>
                        ))
                      )}
                    </div>
                  </section>

                  <section className="mt-6 border-t border-stone-200 pt-5">
                    <div className="flex items-center justify-between">
                      <h3 className="flex items-center gap-2 text-xs font-semibold text-stone-700"><Clock3 size={14} className="text-emerald-600" /> 相关事件</h3>
                      <span className="text-[10px] text-stone-400">{detail?.total_events ?? 0}</span>
                    </div>
                    <div className="mt-4 border-l border-emerald-200 pl-4">
                      {(detail?.events ?? []).length === 0 ? (
                        <p className="text-xs leading-5 text-stone-400">还没有从章节中关联到具体事件。</p>
                      ) : (
                        detail!.events.map((event, index) => (
                          <div key={`${event.name}-${index}`} className="relative pb-5 last:pb-0">
                            <span className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-600" />
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-semibold text-stone-800">{event.name}</span>
                              {event.chapter && <span className="ml-auto shrink-0 rounded bg-stone-100 px-1.5 py-0.5 text-[10px] text-stone-500">{event.chapter}</span>}
                            </div>
                            {event.summary && <p className="mt-1 text-[11px] leading-5 text-stone-500">{event.summary}</p>}
                          </div>
                        ))
                      )}
                    </div>
                  </section>
                </>
              )}
            </div>

            <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-stone-200 bg-white px-5 py-3 sm:px-7">
              <span className="inline-flex items-center gap-1.5 text-[11px] text-stone-400"><MapPin size={12} /> 从此人物展开关系脉络</span>
              <button type="button" onClick={() => onOpenGraph(entity.name)} className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-3 py-2 text-xs font-semibold text-white transition hover:bg-emerald-800">
                查看人物网络 <ArrowUpRight size={13} />
              </button>
            </footer>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}

function formatAttributeName(value: string) {
  const names: Record<string, string> = {
    role_type: '角色类型',
    personality: '性格',
    motivation: '动机',
    behavior_tendency: '行为倾向',
    current_state: '当前处境',
    status: '状态',
    related_characters: '关联角色',
    impact: '影响',
  };
  return names[value] || value.replaceAll('_', ' ');
}
