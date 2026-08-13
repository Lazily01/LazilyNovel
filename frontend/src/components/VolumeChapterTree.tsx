import { useMemo, useRef, useState } from 'react';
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
} from 'lucide-react';
import type { Chapter, Volume } from '../api';
import { searchChapters, type ChapterSearchResult } from '../lib/api/chapters';

interface Props {
  storyId: number;
  volumes: Volume[];
  chapters: Chapter[];
  currentChapterId: number | null;
  collapsed?: boolean;
  onToggleCollapse?: () => void;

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

  creating?: boolean;
}

function chapterDisplayTitle(chapter: Chapter): string {
  const base = `第${chapter.chapter_number}章`;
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
    creating,
  } = props;

  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<ChapterSearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchDone, setSearchDone] = useState(false);
  // M20：搜索防抖 + 请求 ID，避免快输时旧结果覆盖新结果
  const searchReqId = useRef(0);
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  if (collapsed) {
    return (
      <aside className="hidden md:flex w-10 shrink-0 h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col items-center py-2 gap-1.5">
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
                title={`第 ${chapter.chapter_number} 章`}
                className={`w-8 h-8 rounded-lg text-[11px] font-bold tabular-nums flex items-center justify-center transition shrink-0 ${
                  active
                    ? 'bg-emerald-500 text-white shadow-sm'
                    : 'text-stone-500 hover:bg-stone-100 hover:text-stone-900'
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
    <aside className="hidden md:flex w-full h-full rounded-2xl bg-white border border-stone-200/80 shadow-sm flex-col overflow-hidden">
      <div className="px-4 h-12 flex items-center justify-between border-b border-stone-100 shrink-0">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-sm font-semibold text-stone-900">章节目录</span>
          <span className="text-[11px] text-stone-400 tabular-nums">{chapters.length}</span>
        </div>
        <div className="flex items-center gap-1">
          <button
            onClick={() => {
              setSearchOpen((v) => !v);
              if (searchOpen) {
                setSearchQuery('');
                setSearchResults([]);
                setSearchDone(false);
              }
            }}
            title="搜索章节（角色 / 事件 / 设定出处）"
            className={`p-1.5 rounded-lg transition shrink-0 ${
              searchOpen ? 'bg-emerald-50 text-emerald-600' : 'text-stone-400 hover:bg-stone-100 hover:text-stone-700'
            }`}
          >
            <Search size={14} />
          </button>
          {onToggleCollapse && (
            <button
              onClick={onToggleCollapse}
              title="收起章节目录"
              className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition shrink-0"
            >
              <PanelLeftClose size={14} />
            </button>
          )}
        </div>
      </div>

      {searchOpen && (
        <div className="px-3 pt-2 pb-1 border-b border-stone-100 shrink-0">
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
                searchTimer.current = setTimeout(() => {
                  setSearching(true);
                  const myId = ++searchReqId.current;
                  searchChapters(storyId, v.trim())
                    .then((res) => { if (searchReqId.current === myId) setSearchResults(res.results); })
                    .catch(() => { if (searchReqId.current === myId) setSearchResults([]); })
                    .finally(() => {
                      if (searchReqId.current === myId) { setSearching(false); setSearchDone(true); }
                    });
                }, 300);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  setSearchOpen(false);
                  setSearchQuery('');
                  setSearchResults([]);
                  setSearchDone(false);
                }
              }}
              placeholder="搜角色、事件、设定出处…"
              className="w-full px-3 py-2 pr-8 rounded-xl text-xs bg-stone-50 border border-stone-200/80 text-stone-800 placeholder:text-stone-400 outline-none focus:border-emerald-400 focus:bg-white transition"
            />
            {searching && <Loader2 size={13} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-emerald-500 animate-spin" />}
          </div>
          <div className="mt-1 max-h-56 overflow-y-auto">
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
                    <span className="shrink-0 text-[10px] text-stone-400 bg-stone-100 rounded-full px-1.5 py-0.5 tabular-nums">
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

      <div className="flex-1 overflow-y-auto px-2 py-2">
        {volumes.length === 0 ? (
          <div className="px-2 py-6 text-xs text-stone-400 text-center">还没有卷，点下方新建</div>
        ) : (
          <SortableVolumeTree
            volumes={volumes}
            chapters={chapters}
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
          />
        )}
      </div>

      <div className="px-3 py-2 border-t border-stone-100 shrink-0 flex gap-2">
        <button
          onClick={onCreateVolume}
          disabled={creating}
          className="flex-1 flex items-center justify-center gap-1 px-2 py-2 rounded-xl text-xs text-stone-600 hover:bg-emerald-50 hover:text-emerald-700 transition disabled:opacity-40"
        >
          <BookOpen size={12} /> 新建卷
        </button>
      </div>
    </aside>
  );
}

function SortableVolumeTree({
  volumes,
  chapters,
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
}: Omit<Props, 'storyId' | 'collapsed' | 'onToggleCollapse' | 'onCreateVolume' | 'creating'>) {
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
    if (chapter) setActiveDrag({ type: 'chapter', label: chapterDisplayTitle(chapter) });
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
          currentChapterId={currentChapterId}
          syncedChapters={syncedChapters}
          onPickChapter={onPickChapter}
          onRenameVolume={onRenameVolume}
          onDeleteVolume={onDeleteVolume}
          onCreateChapter={onCreateChapter}
          onRenameChapter={onRenameChapter}
          onDeleteChapter={onDeleteChapter}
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
  currentChapterId,
  syncedChapters,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
}: Omit<Props, 'collapsed' | 'onToggleCollapse' | 'onCreateVolume' | 'creating' | 'storyId' | 'onReorderVolumes' | 'onReorderChapters'>) {
  return (
    <div className="space-y-1">
      {volumes.map((volume) => (
        <VolumeNode
          key={volume.id}
          volume={volume}
          chapters={chapters.filter((chapter) => (chapter.volume_id ?? volumes[0]?.id) === volume.id)}
          currentChapterId={currentChapterId}
          syncedChapters={syncedChapters}
          onPickChapter={onPickChapter}
          onRenameVolume={onRenameVolume}
          onDeleteVolume={onDeleteVolume}
          onCreateChapter={onCreateChapter}
          onRenameChapter={onRenameChapter}
          onDeleteChapter={onDeleteChapter}
        />
      ))}
    </div>
  );
}

function VolumeNode({
  volume,
  chapters,
  currentChapterId,
  syncedChapters,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
}: {
  volume: Volume;
  chapters: Chapter[];
  currentChapterId: number | null;
  syncedChapters?: Set<number>;
  onPickChapter: (chapter: Chapter) => void;
  onRenameVolume: (volume: Volume, title: string) => void;
  onDeleteVolume: (volume: Volume) => void;
  onCreateChapter: (volumeId: number) => void;
  onRenameChapter: (chapter: Chapter, title: string) => void;
  onDeleteChapter: (chapter: Chapter) => void;
}) {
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
      <div className="group flex items-center gap-1 px-1.5 py-1 rounded-lg hover:bg-stone-50">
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
            className="flex-1 text-left text-sm font-semibold text-stone-800 truncate"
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

        <span className="text-[10px] text-stone-400 tabular-nums shrink-0">{sortedChapters.length}</span>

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
                  + 新建第一章
                </button>
              ) : (
                <div className="space-y-0.5">
                  {sortedChapters.map((chapter) => (
                    <ChapterRow
                      key={chapter.id}
                      chapter={chapter}
                      active={chapter.id === currentChapterId}
                      synced={syncedChapters?.has(chapter.chapter_number) ?? false}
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
  active,
  synced,
  onPick,
  onRename,
  onDelete,
}: {
  chapter: Chapter;
  active: boolean;
  synced: boolean;
  onPick: (chapter: Chapter) => void;
  onRename: (chapter: Chapter, title: string) => void;
  onDelete: (chapter: Chapter) => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [tmp, setTmp] = useState(chapter.title ?? '');
  const display = chapterDisplayTitle(chapter);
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
      className={`group flex items-center gap-1 rounded-xl px-2 py-1.5 ${
        isDragging ? 'bg-white shadow-md ring-1 ring-emerald-200' : active ? 'bg-emerald-50 text-emerald-900 font-semibold' : 'text-stone-600 hover:bg-stone-50'
      }`}
    >
      <button
        type="button"
        {...attributes}
        {...listeners}
        aria-label={`拖动章节：${display}`}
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
        <button onClick={() => onPick(chapter)} className="flex-1 text-left text-sm truncate">
          {display}
        </button>
      )}

      {synced && !renaming && (
        <span
          className="shrink-0 text-[9px] leading-none px-1 py-0.5 rounded-full bg-emerald-50 text-emerald-600 font-medium"
          title="已同步到作品记忆（AI 可检索此章节）"
        >
          已记忆
        </span>
      )}

      {!renaming && (
        <div className="opacity-0 group-hover:opacity-100 flex items-center gap-0.5 shrink-0">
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
