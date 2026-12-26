import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { AnimatePresence, motion } from 'motion/react';
import {
  Plus,
  Trash2,
  PanelLeftClose,
  PanelLeftOpen,
  ChevronDown,
  ChevronRight,
  GripVertical,
  Pencil,
  Check,
  X,
  BookOpen,
  Search,
  Loader2,
  ShieldAlert,
  Wrench,
} from 'lucide-react';
import type { Chapter, Volume } from '../lib/api';
import {
  replaceInChapters,
  searchChapters,
  type ChapterSearchResult,
  type ReplaceMode,
} from '../lib/api/chapters';
import { checkContracts, repairChapter, type ContractFailure } from '../lib/api/contracts';
import { errorMessage } from "../lib/errors";

interface Props {
  storyId: number;
  volumes: Volume[];
  chapters: Chapter[];
  currentChapterId: number | null;
  collapsed?: boolean;
  onToggleCollapse?: () => void;

  /** 计数单位：小说「章」，剧本作品「集」 */
  unit?: string;

  /** 已同步到知识图谱的章节号（Set<第N章>），已同步的章节显示标识 */
  syncedChapters?: Set<number>;

  onPickChapter: (chapter: Chapter) => void;

  onCreateVolume: () => void;
  onRenameVolume: (volume: Volume, title: string) => void;
  onDeleteVolume: (volume: Volume) => void;

  onCreateChapter: (volumeId: number) => void;
  onRenameChapter: (chapter: Chapter, title: string) => void;
  onDeleteChapter: (chapter: Chapter) => void;
  onReorderVolumes: (volumes: Volume[]) => void;
  onReorderChapters: (chapters: Chapter[]) => void;

  /** 查找替换已落库：通知上层刷新章节列表（被改的章节 id，编辑器据此重载） */
  onReplaceApplied?: (touchedChapterIds: number[]) => void;

  /** 「修这一章」落盘后：通知上层重载这一章正文（与查找替换同一条刷新链路） */
  onChapterRepaired?: (chapterId: number, chapterNumber: number) => void;

  creating?: boolean;
}

/** 目录内部管道：顶层持状态，逐级传给 ChapterRow（不对外暴露） */
interface ContractUiProps {
  /** 交付清单未达标项：章号 → 失败项（用于目录里的「未达标」标记） */
  contractFailures?: Record<number, ContractFailure[]>;
  /** 正在修复的章号（按钮转圈 + 防重复点击） */
  repairingChapterNumber?: number | null;
  /** 修这一章（点目录里的扳手） */
  onRepairChapter?: (chapter: Chapter) => void;
}

/** 修复结论文案（作者只关心「修好了什么」和「为什么没修」） */
export function describeRepair(res: {
  changed?: boolean;
  plan_reason?: string;
  accept_reason?: string;
  before?: { failed?: unknown[]; hard_failed?: string[] };
  after?: { failed?: unknown[]; hard_failed?: string[] };
}): string {
  if (res.changed) {
    const before = res.before?.failed?.length;
    const after = res.after?.failed?.length;
    if (typeof before === 'number' && typeof after === 'number') {
      return after > 0
        ? `未达标 ${before} → ${after} 项（剩余的改不动：多半是字数/风格类）`
        : `未达标 ${before} → 0 项`;
    }
    return '已按交付清单补齐';
  }
  switch (res.plan_reason) {
    case 'nothing-failed':
      return '这一章已全部达标，无需修改';
    case 'no-hard-failure':
      return '只差风格项（钩子/视角等），不自动改写，免得把文风改平';
    case 'no-instruction':
      return '未达标项无法自动改写（如字数不达标），请手动补';
    case 'revision-unchanged':
      return '模型给的一稿与原稿一致，未改动';
    case 'hard-regressed':
      return '改后硬伤反而变多，已丢弃这一稿（原稿保留）';
    case 'template-regressed':
      return '改后模板词变多，已丢弃这一稿（原稿保留）';
    case 'no-improvement':
      return '改后没有变好，已丢弃这一稿（原稿保留）';
    default:
      return '未发现需要修的地方';
  }
}

function chapterDisplayTitle(chapter: Chapter, unit = '章'): string {
  const base = `第${chapter.chapter_number}${unit}`;
  const raw = (chapter.title ?? '').trim();
  if (!raw) return base;

  // 剥掉导入标题里的章号前缀，避免「第1章 第一章 开端」这种重复。
  // 第一章 开端 -> 开端 | 第1402章 殷延鹏 -> 殷延鹏 | Chapter 7 Title -> Title
  // 一、开端 -> 开端 | 1. 开端 -> 开端 | 第 1 章 开始 -> 开始
  const sp = '[\\s\\u3000]*';
  const stripped = raw
    .replace(new RegExp(`^第${sp}[零〇一二三四五六七八九十百千万\\d]+${sp}[章节回卷部集篇段]${sp}`), '')
    .replace(/^(?:Chapter|CHAPTER)\s+\d+[\s\u3000]*/, '')
    .replace(/^[零〇一二三四五六七八九十百千万]+[、,，.][\s\u3000]*/, '')
    .replace(/^\d{1,4}[.、)）,，][\s\u3000]*/, '')
    .replace(/^\d{1,4}\s+/, '')
    .trim();

  return stripped ? `${base} ${stripped}` : base;
}

/** 搜索结果里高亮命中的关键词 */
function Highlighted({ text, terms }: { text: string; terms: string[] }) {
  const cleaned = terms.filter(Boolean);
  if (cleaned.length === 0) return <>{text}</>;
  const escaped = cleaned.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const lowerTerms = cleaned.map((t) => t.toLowerCase());
  const parts = text.split(new RegExp(`(${escaped.join('|')})`, 'gi'));
  return (
    <>
      {parts.map((part, i) =>
        lowerTerms.includes(part.toLowerCase()) ? (
          <mark key={i} className="rounded-sm bg-amber-100 px-0.5 text-amber-900">{part}</mark>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}

const volumeDndId = (id: number) => `volume:${id}`;
const chapterDndId = (id: number) => `chapter:${id}`;

function moveItem<T>(items: T[], from: number, to: number): T[] {
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export default function VolumeChapterTree(props: Props) {
  const {
    storyId,
    volumes,
    chapters,
    currentChapterId,
    collapsed = false,
    onToggleCollapse,
    unit = '章',
    syncedChapters,
    onPickChapter,
    onCreateVolume,
    onRenameVolume,
    onDeleteVolume,
    onCreateChapter,
    onRenameChapter,
    onDeleteChapter,
    onReorderVolumes,
    onReorderChapters,
    onReplaceApplied,
    onChapterRepaired,
    creating,
  } = props;

  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<ChapterSearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchDone, setSearchDone] = useState(false);
  // 替换：replaceText 留空 = 删除命中词
  const [replaceText, setReplaceText] = useState('');
  const [replacing, setReplacing] = useState<ReplaceMode | null>(null);
  // M20：搜索防抖 + 请求 ID，避免快输时旧结果覆盖新结果
  const searchReqId = useRef(0);
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // 交付清单核对（后端零 LLM、不花钱）：结果只用于列表上标出未达标的章，
  // 不阻塞任何编辑操作。只核对「正文长度变了的那几章」，避免每写一段就整本重算。
  const [contractFailures, setContractFailures] = useState<Record<number, ContractFailure[]>>({});
  const [repairingNo, setRepairingNo] = useState<number | null>(null);
  /** 章号 → 上次核对时的正文长度（用来判断哪几章需要重核） */
  const checkedLengths = useRef<Record<number, number>>({});

  const runContractCheck = useCallback(
    async (numbers?: number[]) => {
      try {
        const rows = await checkContracts(storyId, numbers);
        setContractFailures((prev) => {
          // 指定章号时只覆盖这几章（其余章节的结论保持上一次的，避免闪烁）
          const next = numbers ? { ...prev } : {};
          for (const row of rows) {
            if (row.ok) delete next[row.chapter_number];
            else next[row.chapter_number] = row.failed;
          }
          return next;
        });
      } catch {
        // 核对失败静默：这只是提示，不该在写作时弹错误
      }
    },
    [storyId],
  );

  // 正文长度变了（写完一段、保存、修复落盘、切章）→ 停顿一会儿再核对那几章。
  // 延迟给得比较长：作者还在打字时不必反复核。
  const pendingNumbers = useMemo(
    () =>
      chapters
        .filter((c) => checkedLengths.current[c.chapter_number] !== (c.novel_content ?? '').length)
        .map((c) => c.chapter_number),
    [chapters],
  );

  useEffect(() => {
    // 删掉的章：清掉核对记录，避免同一章号将来重用时被跳过
    const alive = new Set(chapters.map((c) => c.chapter_number));
    for (const key of Object.keys(checkedLengths.current)) {
      if (!alive.has(Number(key))) delete checkedLengths.current[Number(key)];
    }
    if (pendingNumbers.length === 0) return;
    const timer = setTimeout(() => {
      for (const no of pendingNumbers) {
        const chapter = chapters.find((c) => c.chapter_number === no);
        if (chapter) checkedLengths.current[no] = (chapter.novel_content ?? '').length;
      }
      void runContractCheck(pendingNumbers);
    }, 1500);
    return () => clearTimeout(timer);
  }, [pendingNumbers, chapters, runContractCheck]);

  const handleRepair = useCallback(
    async (chapter: Chapter) => {
      const no = chapter.chapter_number;
      setRepairingNo(no);
      try {
        const res = await repairChapter(storyId, no);
        const detail = describeRepair(res);
        if (res.changed) {
          toast.success(`第 ${no} 章已修好`, { description: detail });
          onChapterRepaired?.(chapter.id, no);
        } else {
          toast.info(`第 ${no} 章未改动`, { description: detail });
        }
        // 无论改没改都重核这一章：列表标记立刻反映修复结果，
        // 不等上层把新正文传回来（那次核对会再跑一遍，纯规则、不花钱，重了也无所谓）
        await runContractCheck([no]);
      } catch (err) {
        toast.error('修复失败', { description: errorMessage(err, '未知错误') });
      } finally {
        setRepairingNo(null);
      }
    },
    [storyId, onChapterRepaired, runContractCheck],
  );

  const repairProps = {
    contractFailures,
    repairingChapterNumber: repairingNo,
    onRepairChapter: (chapter: Chapter) => void handleRepair(chapter),
  };

  // 搜索中（有关键词）时结果区覆盖目录树，清空关键词后目录恢复
  const searchActive = searchOpen && searchQuery.trim().length > 0;

  const runSearch = useCallback((query: string) => {
    setSearching(true);
    const myId = ++searchReqId.current;
    searchChapters(storyId, query.trim())
      .then((res) => { if (searchReqId.current === myId) setSearchResults(res.results); })
      .catch(() => { if (searchReqId.current === myId) setSearchResults([]); })
      .finally(() => {
        if (searchReqId.current === myId) { setSearching(false); setSearchDone(true); }
      });
  }, [storyId]);

  const closeSearch = useCallback(() => {
    setSearchOpen(false);
    setSearchQuery('');
    setSearchResults([]);
    setSearchDone(false);
    setReplaceText('');
  }, []);

  const doReplace = useCallback(async (mode: ReplaceMode) => {
    const q = searchQuery.trim();
    if (!q || replacing) return;
    setReplacing(mode);
    try {
      const res = await replaceInChapters(storyId, q, replaceText, mode);
      if (!res.done) {
        toast.info(`正文中没有找到「${q}」可替换的内容`);
        return;
      }
      if (mode === 'all') {
        toast.success(`已全部替换 ${res.total_replaced} 处`);
      } else if (res.chapter_id != null) {
        const chapter = chapters.find((c) => c.id === res.chapter_id);
        if (chapter) onPickChapter(chapter);
        if ((res.remaining ?? 0) > 0) {
          toast.info(`第 ${res.chapter_number} 章已替换 1 处，还剩 ${res.remaining} 处`);
        } else {
          toast.success(`第 ${res.chapter_number} 章已替换 1 处，全部完成`);
        }
      }
      onReplaceApplied?.(res.chapters.map((c) => c.chapter_id));
      // 正文变了，刷新搜索结果让命中数/片段保持准确
      if (searchTimer.current) clearTimeout(searchTimer.current);
      runSearch(q);
    } catch (err) {
      toast.error('替换失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setReplacing(null);
    }
  }, [searchQuery, replaceText, replacing, storyId, chapters, onPickChapter, onReplaceApplied, runSearch]);

  if (collapsed) {
    return (
      <aside className="hidden md:flex w-10 shrink-0 h-full rounded-xl bg-[var(--c-surface)] border border-[var(--c-border)] shadow-sm flex-col items-center py-2 gap-1.5">
        <button
          onClick={onToggleCollapse}
          title="展开章节目录"
          className="w-8 h-8 rounded-lg text-stone-500 hover:bg-stone-100 hover:text-stone-900 flex items-center justify-center transition shrink-0"
        >
          <PanelLeftOpen size={15} />
        </button>
        <div className="w-5 h-px bg-stone-200 my-0.5" />
        <div className="flex-1 overflow-y-auto flex flex-col items-center gap-1 w-full px-1">
          {chapters.map((chapter) => {
            const active = chapter.id === currentChapterId;
            return (
              <button
                key={chapter.id}
                onClick={() => onPickChapter(chapter)}
                title={`第 ${chapter.chapter_number} ${unit}`}
                className={`w-8 h-8 rounded-lg text-[11px] font-bold tabular-nums flex items-center justify-center transition shrink-0 border ${
                  active
                    ? 'bg-[var(--c-brand)] text-white shadow-sm border-transparent'
                    : 'text-stone-500 hover:bg-[var(--c-surface-soft)] hover:text-stone-900 border-transparent'
                }`}
              >
                {chapter.chapter_number}
              </button>
            );
          })}
        </div>
      </aside>
    );
  }

  return (
    <aside className="hidden md:flex w-full h-full rounded-xl bg-[var(--c-surface)] border border-[var(--c-border)] shadow-[var(--hv2-shadow-2)] flex-col overflow-hidden">
      <div className="wp2-p-head">
        <div className="min-w-0">
          <div className="wp2-kicker">签架 · RACK</div>
          <div className="flex items-baseline gap-2">
            <span className="wp2-p-title">{unit === '集' ? '剧集目录' : '章节目录'}</span>
            <span className="wp2-p-count">{chapters.length} {unit}</span>
          </div>
        </div>
        <div className="sp">
          <button
            onClick={() => {
              if (searchOpen) closeSearch();
              else setSearchOpen(true);
            }}
            title="搜索章节（角色 / 事件 / 设定出处）"
            className={`wp2-icon-btn ${searchOpen ? 'on' : ''}`}
          >
            <Search size={14} />
          </button>
          {onToggleCollapse && (
            <button
              onClick={onToggleCollapse}
              title="收起章节目录"
              className="wp2-icon-btn"
            >
              <PanelLeftClose size={14} />
            </button>
          )}
        </div>
      </div>

      {searchOpen && (
        <div className={`px-3 pt-2 pb-1 border-b border-[var(--c-border)] ${searchActive ? 'flex-1 min-h-0 flex flex-col' : 'shrink-0'}`}>
          <div className="relative">
            <input
              autoFocus
              value={searchQuery}
              onChange={(e) => {
                const v = e.target.value;
                setSearchQuery(v);
                setSearchDone(false);
                if (!v.trim()) {
                  setSearchResults([]);
                  return;
                }
                // M20：300ms 防抖 + 请求 ID 只接受最新响应，避免快输时旧结果覆盖新结果
                if (searchTimer.current) clearTimeout(searchTimer.current);
                searchTimer.current = setTimeout(() => runSearch(v.trim()), 300);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') closeSearch();
              }}
              placeholder="搜角色、事件、设定出处…"
              className="w-full px-3 py-2 pr-8 rounded-xl text-xs bg-stone-50 border border-stone-200/80 text-stone-800 placeholder:text-stone-400 outline-none focus:border-emerald-400 focus:bg-white transition"
            />
            {searching && <Loader2 size={13} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-emerald-500 animate-spin" />}
          </div>
          {searchActive && (
            <div className="mt-1.5">
              <input
                value={replaceText}
                onChange={(e) => setReplaceText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void doReplace('next');
                  if (e.key === 'Escape') closeSearch();
                }}
                placeholder="替换为…（留空即删除）"
                className="w-full px-3 py-2 pr-8 rounded-xl text-xs bg-stone-50 border border-stone-200/80 text-stone-800 placeholder:text-stone-400 outline-none focus:border-emerald-400 focus:bg-white transition"
              />
              <div className="mt-1.5 flex items-center justify-between gap-1">
                <span className="text-[11px] text-stone-400 tabular-nums">
                  {searchResults.length > 0
                    ? `共 ${searchResults.reduce((sum, r) => sum + r.hit_count, 0)} 处命中`
                    : '\u00a0'}
                </span>
                <div className="flex gap-1 shrink-0">
                  <button
                    onClick={() => void doReplace('next')}
                    disabled={replacing !== null}
                    title="替换第一处命中并跳到该章（连点逐条替换）"
                    className="px-2 py-1 rounded-lg text-[11px] font-medium bg-emerald-500 text-white hover:bg-emerald-600 active:bg-emerald-700 transition inline-flex items-center gap-1"
                  >
                    {replacing === 'next' ? <Loader2 size={11} className="animate-spin" /> : null}
                    替换
                  </button>
                  <button
                    onClick={() => void doReplace('all')}
                    disabled={replacing !== null}
                    title="把全书命中的关键词全部替换"
                    className="px-2 py-1 rounded-lg text-[11px] font-medium bg-emerald-500 text-white hover:bg-emerald-600 active:bg-emerald-700 transition inline-flex items-center gap-1"
                  >
                    {replacing === 'all' ? <Loader2 size={11} className="animate-spin" /> : null}
                    全部替换
                  </button>
                </div>
              </div>
            </div>
          )}
          <div className={`mt-1 ${searchActive ? 'flex-1 min-h-0 overflow-y-auto' : 'max-h-56 overflow-y-auto'}`}>
            {searchQuery.trim() && !searching && searchDone && searchResults.length === 0 && (
              <div className="px-2 py-3 text-xs text-stone-400 text-center">没有找到「{searchQuery.trim()}」相关章节</div>
            )}
            {searchResults.map((r) => {
              const searchTerms = searchQuery.trim().split(/\s+/).filter(Boolean);
              return (
                <button
                  key={r.id}
                  onClick={() => {
                    const chapter = chapters.find((c) => c.id === r.id);
                    if (chapter) onPickChapter(chapter);
                  }}
                  className="w-full text-left px-2 py-2 rounded-lg hover:bg-emerald-50/60 transition group"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs font-medium text-stone-700 group-hover:text-emerald-700 truncate">
                      第{r.chapter_number}章{r.title ? ` ${r.title}` : ''}
                    </div>
                    <span className="shrink-0 text-[11px] text-stone-400 bg-stone-100 rounded-full px-1.5 py-0.5 tabular-nums">
                      {r.hit_count} 处
                    </span>
                  </div>
                  {r.snippets.map((snippet, si) => (
                    <div key={si} className="text-[11px] leading-relaxed text-stone-400 mt-0.5 line-clamp-2">
                      <Highlighted text={snippet} terms={searchTerms} />
                    </div>
                  ))}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {!searchActive && (
        <div className="wp2-rack">
          {volumes.length === 0 ? (
          <div className="px-2 py-6 text-xs text-stone-400 text-center">还没有卷，点下方新建</div>
        ) : (
          <SortableVolumeTree
            volumes={volumes}
            chapters={chapters}
            unit={unit}
            currentChapterId={currentChapterId}
            syncedChapters={syncedChapters}
            onPickChapter={onPickChapter}
            onRenameVolume={onRenameVolume}
            onDeleteVolume={onDeleteVolume}
            onCreateChapter={onCreateChapter}
            onRenameChapter={onRenameChapter}
            onDeleteChapter={onDeleteChapter}
            onReorderVolumes={onReorderVolumes}
            onReorderChapters={onReorderChapters}
            contractFailures={repairProps.contractFailures}
            repairingChapterNumber={repairProps.repairingChapterNumber}
            onRepairChapter={repairProps.onRepairChapter}
          />
        )}
        </div>
      )}

      {!searchActive && (
        <div className="wp2-rack-foot flex gap-2">
          <button
            onClick={onCreateVolume}
            disabled={creating}
            className="wp2-rack-foot-btn"
          >
            <BookOpen size={12} /> 新建卷
          </button>
        </div>
      )}
    </aside>
  );
}

function SortableVolumeTree({
  volumes,
  chapters,
  unit = '章',
  currentChapterId,
  syncedChapters,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
  onReorderVolumes,
  onReorderChapters,
  contractFailures,
  repairingChapterNumber,
  onRepairChapter,
}: Omit<Props, 'storyId' | 'collapsed' | 'onToggleCollapse' | 'onCreateVolume' | 'creating'> &
  ContractUiProps) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 180, tolerance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const [activeDrag, setActiveDrag] = useState<{ type: 'volume' | 'chapter'; label: string } | null>(null);

  const handleDragStart = ({ active }: DragStartEvent) => {
    const id = String(active.id);
    if (id.startsWith('volume:')) {
      const volume = volumes.find((item) => volumeDndId(item.id) === id);
      if (volume) setActiveDrag({ type: 'volume', label: volume.title });
      return;
    }
    const chapter = chapters.find((item) => chapterDndId(item.id) === id);
    if (chapter) setActiveDrag({ type: 'chapter', label: chapterDisplayTitle(chapter, unit) });
  };

  const handleDragEnd = ({ active, over }: DragEndEvent) => {
    setActiveDrag(null);
    if (!over || active.id === over.id) return;

    const activeId = String(active.id);
    const overId = String(over.id);
    if (activeId.startsWith('volume:') && overId.startsWith('volume:')) {
      const from = volumes.findIndex((item) => volumeDndId(item.id) === activeId);
      const to = volumes.findIndex((item) => volumeDndId(item.id) === overId);
      if (from >= 0 && to >= 0 && from !== to) onReorderVolumes(moveItem(volumes, from, to));
      return;
    }

    if (!activeId.startsWith('chapter:')) return;
    const source = chapters.find((chapter) => chapterDndId(chapter.id) === activeId);
    if (!source) return;

    const targetVolumeId = overId.startsWith('volume:')
      ? Number(overId.slice('volume:'.length))
      : chapters.find((chapter) => chapterDndId(chapter.id) === overId)?.volume_id;
    if (!targetVolumeId || !volumes.some((volume) => volume.id === targetVolumeId)) return;

    const grouped = new Map<number, Chapter[]>();
    const defaultVolumeId = volumes[0]?.id;
    for (const volume of volumes) {
      grouped.set(
        volume.id,
        chapters
          .filter((chapter) => (chapter.volume_id ?? defaultVolumeId) === volume.id && chapter.id !== source.id)
          .sort((a, b) => a.chapter_number - b.chapter_number),
      );
    }

    const targetChapters = grouped.get(targetVolumeId) ?? [];
    const overChapter = chapters.find((chapter) => chapterDndId(chapter.id) === overId);
    const targetIndex = overChapter && overChapter.volume_id === targetVolumeId
      ? targetChapters.findIndex((chapter) => chapter.id === overChapter.id)
      : targetChapters.length;
    targetChapters.splice(Math.max(0, targetIndex), 0, { ...source, volume_id: targetVolumeId });

    const next = volumes.flatMap((volume) => grouped.get(volume.id) ?? []);
    onReorderChapters(next);
  };

  return (
    <DndContext
      sensors={sensors}
      onDragStart={handleDragStart}
      onDragCancel={() => setActiveDrag(null)}
      onDragEnd={handleDragEnd}
    >
      <SortableContext items={volumes.map((volume) => volumeDndId(volume.id))} strategy={verticalListSortingStrategy}>
        <VolumeList
          volumes={volumes}
          chapters={chapters}
          unit={unit}
          currentChapterId={currentChapterId}
          syncedChapters={syncedChapters}
          onPickChapter={onPickChapter}
          onRenameVolume={onRenameVolume}
          onDeleteVolume={onDeleteVolume}
          onCreateChapter={onCreateChapter}
          onRenameChapter={onRenameChapter}
          onDeleteChapter={onDeleteChapter}
          contractFailures={contractFailures}
          repairingChapterNumber={repairingChapterNumber}
          onRepairChapter={onRepairChapter}
        />
      </SortableContext>
      <DragOverlay dropAnimation={null}>
        {activeDrag ? (
          <div className="rounded-lg border border-emerald-200 bg-white px-3 py-2 text-xs font-semibold text-stone-800 shadow-lg">
            <GripVertical size={12} className="mr-1 inline text-emerald-500" />
            {activeDrag.label}
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

function VolumeList({
  volumes,
  chapters,
  unit = '章',
  currentChapterId,
  syncedChapters,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
  contractFailures,
  repairingChapterNumber,
  onRepairChapter,
}: Omit<Props, 'collapsed' | 'onToggleCollapse' | 'onCreateVolume' | 'creating' | 'storyId' | 'onReorderVolumes' | 'onReorderChapters'> &
  ContractUiProps) {
  return (
    <div className="space-y-1">
      {volumes.map((volume) => (
        <VolumeNode
          key={volume.id}
          volume={volume}
          chapters={chapters.filter((chapter) => (chapter.volume_id ?? volumes[0]?.id) === volume.id)}
          unit={unit}
          currentChapterId={currentChapterId}
          syncedChapters={syncedChapters}
          onPickChapter={onPickChapter}
          onRenameVolume={onRenameVolume}
          onDeleteVolume={onDeleteVolume}
          onCreateChapter={onCreateChapter}
          onRenameChapter={onRenameChapter}
          onDeleteChapter={onDeleteChapter}
          contractFailures={contractFailures}
          repairingChapterNumber={repairingChapterNumber}
          onRepairChapter={onRepairChapter}
        />
      ))}
    </div>
  );
}

function VolumeNode({
  volume,
  chapters,
  unit = '章',
  currentChapterId,
  syncedChapters,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
  contractFailures,
  repairingChapterNumber,
  onRepairChapter,
}: {
  volume: Volume;
  chapters: Chapter[];
  unit?: string;
  currentChapterId: number | null;
  syncedChapters?: Set<number>;
  contractFailures?: Record<number, ContractFailure[]>;
  repairingChapterNumber?: number | null;
  onRepairChapter?: (chapter: Chapter) => void;
  onPickChapter: (chapter: Chapter) => void;
  onRenameVolume: (volume: Volume, title: string) => void;
  onDeleteVolume: (volume: Volume) => void;
  onCreateChapter: (volumeId: number) => void;
  onRenameChapter: (chapter: Chapter, title: string) => void;
  onDeleteChapter: (chapter: Chapter) => void;
} & ContractUiProps) {
  const [open, setOpen] = useState(true);
  const [renaming, setRenaming] = useState(false);
  const [tmpTitle, setTmpTitle] = useState(volume.title);
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: volumeDndId(volume.id),
    data: { type: 'volume' },
  });
  const volumeStyle = {
    transform: CSS.Transform.toString(transform),
    transition,
    zIndex: isDragging ? 2 : undefined,
  };

  const sortedChapters = useMemo(
    () => [...chapters].sort((a, b) => a.chapter_number - b.chapter_number),
    [chapters],
  );

  const commitRename = () => {
    const title = tmpTitle.trim();
    setRenaming(false);
    if (title && title !== volume.title) onRenameVolume(volume, title);
    else setTmpTitle(volume.title);
  };

  return (
    <motion.div ref={setNodeRef} style={volumeStyle} layout className={isDragging ? 'opacity-60' : undefined}>
      <div className="group wp2-vol">
        <button
          onClick={() => setOpen((value) => !value)}
          className="p-0.5 rounded text-stone-400 hover:text-stone-700 shrink-0"
          title={open ? '折叠' : '展开'}
        >
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        </button>

        {renaming ? (
          <input
            autoFocus
            value={tmpTitle}
            onChange={(event) => setTmpTitle(event.target.value)}
            onBlur={commitRename}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commitRename();
              if (event.key === 'Escape') {
                setTmpTitle(volume.title);
                setRenaming(false);
              }
            }}
            className="flex-1 min-w-0 px-1.5 py-0.5 text-sm border border-emerald-400 rounded focus:outline-none"
          />
        ) : (
          <button
            onDoubleClick={() => {
              setTmpTitle(volume.title);
              setRenaming(true);
            }}
            className="wp2-vol-title flex-1"
            title="双击重命名"
          >
            {volume.title}
          </button>
        )}

        <button
          type="button"
          {...attributes}
          {...listeners}
          aria-label={`拖动卷：${volume.title}`}
          title="拖动排序"
          className="order-first p-1 rounded text-stone-300 opacity-0 group-hover:opacity-100 hover:text-stone-600 touch-none cursor-grab active:cursor-grabbing"
        >
          <GripVertical size={12} />
        </button>

        <span className="wp2-vol-n tabular-nums shrink-0">{sortedChapters.length}</span>

        <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 shrink-0">
          <button
            onClick={() => {
              setTmpTitle(volume.title);
              setRenaming(true);
            }}
            className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            title="重命名"
          >
            <Pencil size={11} />
          </button>
          <button
            onClick={() => onCreateChapter(volume.id)}
            className="p-1 rounded text-stone-400 hover:bg-emerald-50 hover:text-emerald-600"
            title="新建章节"
          >
            <Plus size={12} />
          </button>
          <button
            onClick={() => onDeleteVolume(volume)}
            className="p-1 rounded text-stone-400 hover:bg-rose-50 hover:text-rose-600"
            title="删除卷"
          >
            <Trash2 size={11} />
          </button>
        </div>
      </div>

      <SortableContext items={sortedChapters.map((chapter) => chapterDndId(chapter.id))} strategy={verticalListSortingStrategy}>
        <AnimatePresence initial={false}>
          {open && (
            <motion.div
              key="chapters"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.16, ease: 'easeOut' }}
              className="ml-4 mt-0.5 mb-1 overflow-hidden"
            >
              {sortedChapters.length === 0 ? (
                <button
                  onClick={() => onCreateChapter(volume.id)}
                  className="w-full text-left text-xs text-stone-400 hover:text-emerald-600 px-2 py-1.5 rounded transition"
                >
                  + 新建第一{unit}
                </button>
              ) : (
                <div className="space-y-0.5">
                  {/* 全部章节平铺：目录即现实（规划与实体分离，无预建空章），
                      点击即切换，当前章高亮。 */}
                  {sortedChapters.map((chapter) => (
                    <ChapterRow
                      key={chapter.id}
                      chapter={chapter}
                      unit={unit}
                      active={chapter.id === currentChapterId}
                      synced={syncedChapters?.has(chapter.chapter_number) ?? false}
                      failures={contractFailures?.[chapter.chapter_number]}
                      repairing={repairingChapterNumber === chapter.chapter_number}
                      onRepair={onRepairChapter ? () => onRepairChapter(chapter) : undefined}
                      onPick={onPickChapter}
                      onRename={onRenameChapter}
                      onDelete={onDeleteChapter}
                    />
                  ))}
                </div>
              )}
            </motion.div>
          )}
        </AnimatePresence>
      </SortableContext>
    </motion.div>
  );
}

function ChapterRow({
  chapter,
  unit = '章',
  active,
  synced,
  failures,
  repairing = false,
  onRepair,
  onPick,
  onRename,
  onDelete,
}: {
  chapter: Chapter;
  unit?: string;
  active: boolean;
  synced: boolean;
  /** 交付清单未达标项（后端核对结果，空 = 已达标或未核对） */
  failures?: ContractFailure[];
  repairing?: boolean;
  onRepair?: () => void;
  onPick: (chapter: Chapter) => void;
  onRename: (chapter: Chapter, title: string) => void;
  onDelete: (chapter: Chapter) => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [tmp, setTmp] = useState(chapter.title ?? '');
  const display = chapterDisplayTitle(chapter, unit);
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: chapterDndId(chapter.id),
    data: { type: 'chapter' },
  });
  const chapterStyle = {
    transform: CSS.Transform.toString(transform),
    transition,
    zIndex: isDragging ? 2 : undefined,
  };

  const commit = () => {
    const title = tmp.trim();
    setRenaming(false);
    if (title !== (chapter.title ?? '').trim()) onRename(chapter, title);
  };

  return (
    <motion.div
      ref={setNodeRef}
      style={chapterStyle}
      layout
      className={`group wp2-slip-item ${
        isDragging ? 'is-drag' : active ? 'on' : ''
      }`}
      onClick={() => {
        if (!renaming && !isDragging) onPick(chapter);
      }}
    >
      <button
        type="button"
        {...attributes}
        {...listeners}
        onClick={(event) => event.stopPropagation()}
        aria-label={`拖动${unit}：${display}`}
        title="拖动排序或移动到其它卷"
        className="shrink-0 p-1 rounded text-stone-300 opacity-0 group-hover:opacity-100 hover:text-stone-600 touch-none cursor-grab active:cursor-grabbing"
      >
        <GripVertical size={11} />
      </button>
      {renaming ? (
        <div className="flex-1 flex items-center gap-1">
          <input
            autoFocus
            value={tmp}
            onChange={(event) => setTmp(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commit();
              if (event.key === 'Escape') {
                setTmp(chapter.title ?? '');
                setRenaming(false);
              }
            }}
            placeholder={display}
            className="flex-1 min-w-0 px-1.5 py-0.5 text-sm border border-emerald-400 rounded focus:outline-none"
          />
          <button onMouseDown={commit} className="p-1 rounded text-emerald-600 hover:bg-emerald-50">
            <Check size={11} />
          </button>
          <button
            onMouseDown={() => {
              setTmp(chapter.title ?? '');
              setRenaming(false);
            }}
            className="p-1 rounded text-stone-400 hover:bg-stone-100"
          >
            <X size={11} />
          </button>
        </div>
      ) : (
        <button
          onClick={(event) => {
            event.stopPropagation();
            onPick(chapter);
          }}
          className="wp2-slip-title text-sm" title={display}
        >
          {display}
        </button>
      )}

      {synced && !renaming && (
        <span
          className="wp2-slip-synced shrink-0 text-[11px] leading-none px-1.5 py-0.5 rounded-full bg-success-50 text-success-600 font-medium"
          title="已同步到作品记忆（AI 可检索此章节）"
        >
          已记忆
        </span>
      )}

      {!renaming && failures && failures.length > 0 && (
        <span
          className="wp2-slip-warning shrink-0 inline-flex items-center gap-0.5 text-[11px] leading-none px-1.5 py-0.5 rounded-full bg-amber-50 text-amber-700 font-medium"
          title={`未达标（${failures.length} 项）：\n${failures.map((f) => `· ${f.detail}`).join('\n')}`}
        >
          <ShieldAlert size={12} aria-hidden="true" />
          <span>未达标</span>
        </span>
      )}

      {!renaming && (
        <div className="wp2-slip-ops opacity-0 group-hover:opacity-100 flex items-center gap-0.5 shrink-0">
          {onRepair && (
            <button
              onClick={(event) => {
                event.stopPropagation();
                onRepair();
              }}
              disabled={repairing}
              className={`p-1 rounded hover:bg-amber-50 hover:text-amber-700 disabled:opacity-60 ${
                failures && failures.length > 0 ? 'text-amber-600' : 'text-stone-400'
              }`}
              title="修这一章：按交付清单定向修复（最多一次模型调用；只变好才落盘）"
            >
              {repairing ? <Loader2 size={11} className="animate-spin" /> : <Wrench size={11} />}
            </button>
          )}
          <button
            onClick={(event) => {
              event.stopPropagation();
              setTmp(chapter.title ?? '');
              setRenaming(true);
            }}
            className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            title="重命名"
          >
            <Pencil size={11} />
          </button>
          <button
            onClick={(event) => {
              event.stopPropagation();
              onDelete(chapter);
            }}
            className="p-1 rounded text-stone-400 hover:bg-rose-50 hover:text-rose-600"
            title="删除章节"
          >
            <Trash2 size={11} />
          </button>
        </div>
      )}
    </motion.div>
  );
}
