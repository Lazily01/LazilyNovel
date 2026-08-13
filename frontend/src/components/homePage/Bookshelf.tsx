/**
 * 首页书架区：Bookshelf 容器 + BookshelfBook 单本书 + NewBookCard + EditTitleModal。
 * 全部状态由父组件管理（stories/exportingId/editing），本文件只渲染并向上抛事件。
 */
import { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { Download, FileText, FileType, ImagePlus, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';
import { mangaThumbUrl, type Story } from '../../api';

const BOOK_PALETTES = [
  { cover: '#24342d', accent: '#86efac' },
  { cover: '#5b3026', accent: '#fcd34d' },
  { cover: '#263a5a', accent: '#93c5fd' },
  { cover: '#3f4c24', accent: '#d9f99d' },
  { cover: '#463257', accent: '#e9d5ff' },
  { cover: '#5b2930', accent: '#fecaca' },
];

function pickPalette(seed: number) {
  return BOOK_PALETTES[Math.abs(seed) % BOOK_PALETTES.length];
}

type BookAction = 'edit' | 'export' | 'export-md' | 'export-txt' | 'delete' | 'cover';

interface BookshelfProps {
  stories: Story[];
  onSelect: (s: Story) => void;
  onCreate: () => void;
  onEdit: (s: Story) => void;
  onDelete: (id: number) => void;
  onExport: (s: Story) => void;
  onExportMd: (s: Story) => void;
  onExportTxt: (s: Story) => void;
  onCover: (id: number) => void;
  exportingId: number | null;
}

export function Bookshelf({
  stories,
  onSelect,
  onCreate,
  onEdit,
  onDelete,
  onExport,
  onExportMd,
  onExportTxt,
  onCover,
  exportingId,
}: BookshelfProps) {
  return (
    <section aria-labelledby="all-works-title">
      <div className="mb-3 flex items-end justify-between gap-3">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-stone-400">作品库</div>
          <div className="mt-1 flex items-baseline gap-2">
            <h2 id="all-works-title" className="text-base font-bold text-stone-900">所有作品</h2>
            <span className="text-xs text-stone-400">{stories.length} 部</span>
          </div>
        </div>
        <button onClick={onCreate} className="ghost-button inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
          <Plus size={13} />
          新建作品
        </button>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {stories.map((s, index) => (
          <BookshelfBook
            key={s.id}
            story={s}
            index={index}
            onClick={() => onSelect(s)}
            exporting={exportingId === s.id}
            onAction={(kind) => {
              if (kind === 'edit') onEdit(s);
              if (kind === 'delete') onDelete(s.id);
              if (kind === 'export') onExport(s);
              if (kind === 'export-md') onExportMd(s);
              if (kind === 'export-txt') onExportTxt(s);
              if (kind === 'cover') onCover(s.id);
            }}
          />
        ))}
        <NewBookCard onClick={onCreate} />
      </div>
    </section>
  );
}

interface BookshelfBookProps {
  story: Story;
  index: number;
  onClick: () => void;
  onAction: (kind: BookAction) => void;
  exporting: boolean;
}

function BookshelfBook({ story, index, onClick, onAction, exporting }: BookshelfBookProps) {
  const palette = pickPalette(story.id);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  // 点击外部关闭菜单
  useEffect(() => {
    if (!exportMenuOpen) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setExportMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [exportMenuOpen]);

  return (
    <motion.article
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: Math.min(index * 0.04, 0.2), ease: 'easeOut' }}
      className="group relative min-w-0"
    >
      <button
        onClick={onClick}
        className="surface-hover relative flex min-h-[166px] w-full gap-3 overflow-hidden p-3 text-left transition-transform duration-200 hover:-translate-y-0.5 focus:outline-none focus:ring-2 focus:ring-emerald-200"
      >
        <div className="relative w-[76px] shrink-0 overflow-hidden rounded-lg sm:w-[84px]" style={{ background: palette.cover }}>
          <div className="absolute inset-x-2 top-3 h-px opacity-60" style={{ background: palette.accent }} />
          <div className="absolute inset-x-2 top-5 h-px opacity-30" style={{ background: palette.accent }} />
          {story.cover_image ? (
            <img
              src={mangaThumbUrl(story.cover_image, 480) ?? ''}
              alt=""
              className="absolute inset-0 h-full w-full object-cover"
              loading="lazy"
              decoding="async"
            />
          ) : (
            <div className="flex h-full items-center justify-center p-3 text-center text-3xl font-black" style={{ color: palette.accent }}>
              {story.title.slice(0, 1)}
            </div>
          )}
          <div className="absolute inset-x-0 bottom-0 h-1" style={{ background: palette.accent }} />
        </div>

        <div className="min-w-0 flex-1 pr-7">
          <div className="text-sm font-bold leading-5 text-stone-900 line-clamp-2">{story.title}</div>
          <div className="mt-1.5 text-xs leading-5 text-stone-500 line-clamp-2">
            {story.description || '还没有简介，从第一章开始写吧。'}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[10px] text-stone-400">
            <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.genre || '长篇小说'}</span>
            {story.era && <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.era}</span>}
          </div>
          <div className="mt-2.5 flex items-center gap-1 text-[10px] text-stone-400">
            <ClockIcon />
            {new Date(story.created_at).toLocaleDateString('zh-CN')}
          </div>
        </div>
      </button>

      <div className="absolute right-3 top-3 z-10 flex items-center gap-0.5 rounded-lg border border-stone-200 bg-white/95 p-0.5 shadow-sm backdrop-blur-sm opacity-100 transition-opacity sm:pointer-events-none sm:opacity-0 sm:group-hover:pointer-events-auto sm:group-hover:opacity-100 sm:group-focus-within:pointer-events-auto sm:group-focus-within:opacity-100">
        <button
          onClick={(e) => {
            e.stopPropagation();
            onAction('cover');
          }}
          title="上传封面"
          aria-label="上传封面"
          className="rounded-md p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-900"
        >
          <ImagePlus size={12} />
        </button>
        <button
          onClick={(e) => {
            e.stopPropagation();
            onAction('edit');
          }}
          title="重命名"
          aria-label="重命名"
          className="rounded-md p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-900"
        >
          <Pencil size={12} />
        </button>
        <div className="relative" ref={menuRef}>
          <button
            onClick={(e) => {
              e.stopPropagation();
              setExportMenuOpen(!exportMenuOpen);
            }}
            disabled={exporting}
            title="导出"
            aria-label="导出"
            className="rounded-md p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-900 disabled:opacity-40"
          >
            {exporting ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />}
          </button>
          {exportMenuOpen && (
            <div className="absolute right-0 top-full z-50 mt-2 w-36 rounded-lg border border-stone-200 bg-white py-1 shadow-lg">
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export-md');
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
              >
                <FileText size={12} className="text-stone-400" /> Markdown (.md)
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export-txt');
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
              >
                <FileType size={12} className="text-stone-400" /> 纯文本 (.txt)
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export');
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
              >
                <Download size={12} className="text-stone-400" /> 备份包 (.zip)
              </button>
            </div>
          )}
        </div>
        <button
          onClick={(e) => {
            e.stopPropagation();
            onAction('delete');
          }}
          title="删除"
          aria-label="删除"
          className="rounded-md p-1.5 text-stone-500 hover:bg-rose-50 hover:text-rose-600"
        >
          <Trash2 size={12} />
        </button>
      </div>
    </motion.article>
  );
}

function ClockIcon() {
  return <span className="h-1.5 w-1.5 rounded-full bg-stone-300" aria-hidden="true" />;
}

function NewBookCard({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="surface-hover group flex min-h-[166px] w-full items-center justify-center gap-3 border-dashed bg-stone-50/50 p-4 text-left transition-colors hover:border-emerald-300 hover:bg-emerald-50/50"
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-stone-200 bg-white text-stone-400 transition-colors group-hover:border-emerald-300 group-hover:text-emerald-600">
        <Plus size={18} />
      </span>
      <span>
        <span className="block text-sm font-semibold text-stone-700">新建作品</span>
        <span className="mt-0.5 block text-xs text-stone-400">从一个新故事开始</span>
      </span>
    </button>
  );
}

interface EditTitleModalProps {
  story: Story | null;
  onClose: () => void;
  onSave: (id: number, title: string, desc: string) => Promise<void>;
}

export function EditTitleModal({ story, onClose, onSave }: EditTitleModalProps) {
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (story) {
      setTitle(story.title);
      setDesc(story.description ?? '');
    }
  }, [story]);

  if (!story) return null;

  const handleSave = async () => {
    setBusy(true);
    try {
      await onSave(story.id, title.trim() || '未命名作品', desc.trim());
      onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-stone-900/30 backdrop-blur-sm p-4 animate-fade-in-up"
      onClick={onClose}
    >
      <div className="w-full max-w-md surface overflow-hidden" onClick={(e) => e.stopPropagation()}>
        <div className="px-5 py-4 soft-divider flex items-center justify-between">
          <h3 className="text-sm font-bold text-stone-900">编辑作品信息</h3>
          <button onClick={onClose} className="p-1 rounded text-stone-400 hover:text-stone-700 hover:bg-stone-100">
            <X size={16} />
          </button>
        </div>
        <div className="p-5 space-y-3">
          <input
            autoFocus
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="作品标题"
            className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm focus:outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100"
          />
          <textarea
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            rows={3}
            placeholder="简介（可选）"
            className="w-full px-3 py-2 rounded-lg border border-stone-300 text-sm focus:outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100 resize-none"
          />
        </div>
        <div className="px-5 py-3 soft-divider bg-stone-50 flex justify-end gap-2">
          <button onClick={onClose} className="ghost-button px-4 py-2 text-sm">
            取消
          </button>
          <button onClick={handleSave} disabled={busy} className="brand-button px-5 py-2 text-sm disabled:opacity-40">
            {busy ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </div>
  );
}
