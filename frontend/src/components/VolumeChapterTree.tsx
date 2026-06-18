import { useMemo, useState } from 'react';
import {
  Plus,
  Trash2,
  PanelLeftClose,
  PanelLeftOpen,
  ChevronDown,
  ChevronRight,
  Pencil,
  Check,
  X,
  BookOpen,
} from 'lucide-react';
import type { Chapter, Volume } from '../api';

interface Props {
  volumes: Volume[];
  chapters: Chapter[];
  currentChapterId: number | null;
  collapsed?: boolean;
  onToggleCollapse?: () => void;

  onPickChapter: (chapter: Chapter) => void;

  onCreateVolume: () => void;
  onRenameVolume: (volume: Volume, title: string) => void;
  onDeleteVolume: (volume: Volume) => void;

  onCreateChapter: (volumeId: number) => void;
  onRenameChapter: (chapter: Chapter, title: string) => void;
  onDeleteChapter: (chapter: Chapter) => void;

  creating?: boolean;
}

function chapterDisplayTitle(chapter: Chapter): string {
  const base = `第${chapter.chapter_number}章`;
  const title = (chapter.title ?? '').trim();
  return title ? `${base} ${title}` : base;
}

export default function VolumeChapterTree(props: Props) {
  const {
    volumes,
    chapters,
    currentChapterId,
    collapsed = false,
    onToggleCollapse,
    onPickChapter,
    onCreateVolume,
    onRenameVolume,
    onDeleteVolume,
    onCreateChapter,
    onRenameChapter,
    onDeleteChapter,
    creating,
  } = props;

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
                title={`第 ${chapter.chapter_number} 话`}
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

      <div className="flex-1 overflow-y-auto px-2 py-2">
        {volumes.length === 0 ? (
          <div className="px-2 py-6 text-xs text-stone-400 text-center">还没有卷，点下方新建</div>
        ) : (
          <VolumeList
            volumes={volumes}
            chapters={chapters}
            currentChapterId={currentChapterId}
            onPickChapter={onPickChapter}
            onRenameVolume={onRenameVolume}
            onDeleteVolume={onDeleteVolume}
            onCreateChapter={onCreateChapter}
            onRenameChapter={onRenameChapter}
            onDeleteChapter={onDeleteChapter}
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

function VolumeList({
  volumes,
  chapters,
  currentChapterId,
  onPickChapter,
  onRenameVolume,
  onDeleteVolume,
  onCreateChapter,
  onRenameChapter,
  onDeleteChapter,
}: Omit<Props, 'collapsed' | 'onToggleCollapse' | 'onCreateVolume' | 'creating'>) {
  return (
    <div className="space-y-1">
      {volumes.map((volume) => (
        <VolumeNode
          key={volume.id}
          volume={volume}
          chapters={chapters.filter((chapter) => chapter.volume_id === volume.id)}
          currentChapterId={currentChapterId}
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
    <div>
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

      {open && (
        <div className="ml-4 mt-0.5 mb-1">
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
                  onPick={onPickChapter}
                  onRename={onRenameChapter}
                  onDelete={onDeleteChapter}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ChapterRow({
  chapter,
  active,
  onPick,
  onRename,
  onDelete,
}: {
  chapter: Chapter;
  active: boolean;
  onPick: (chapter: Chapter) => void;
  onRename: (chapter: Chapter, title: string) => void;
  onDelete: (chapter: Chapter) => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [tmp, setTmp] = useState(chapter.title ?? '');
  const display = chapterDisplayTitle(chapter);

  const commit = () => {
    const title = tmp.trim();
    setRenaming(false);
    if (title !== (chapter.title ?? '').trim()) onRename(chapter, title);
  };

  return (
    <div
      className={`group flex items-center gap-1 rounded-xl px-2 py-1.5 ${
        active ? 'bg-emerald-50 text-emerald-900 font-semibold' : 'text-stone-600 hover:bg-stone-50'
      }`}
    >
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
    </div>
  );
}
