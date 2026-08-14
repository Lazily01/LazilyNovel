/**
 * 首页书架区：Bookshelf 容器 + BookshelfBook 单本书 + NewBookCard + EditTitleModal。
 * 全部状态由父组件管理（stories/exportingId/editing），本文件只渲染并向上抛事件。
 *
 * 企业级信息密度：每张书卡展示 章节数 / 总字数 / 最近更新（来自 serialize_story
 * 的计算字段），替换旧的低密度「创建日期」。
 */
import { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { Clock3, Download, FileText, FileType, ImagePlus, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';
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

function formatWords(n: number | undefined): string {
  if (!n) return '0 字';
  if (n >= 10000) return `${(n / 10000).toFixed(1)} 万字`;
  return `${n.toLocaleString()} 字`;
}

function formatUpdated(iso: string | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  const now = new Date();
  const diffDays = Math.floor((now.getTime() - d.getTime()) / 86400000);
  if (diffDays <= 0) return '今天更新';
  if (diffDays === 1) return '昨天更新';
  if (diffDays < 7) return `${diffDays} 天前更新`;
  return d.toLocaleDateString('zh-CN');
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
            <h2 id="all-works-title" className="font-display text-base font-bold text-stone-900">所有作品</h2>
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
        className="surface-hover relative flex min-h-[166px] w-full gap-3.5 overflow-hidden p-3.5 text-left transition-transform duration-200 hover:-translate-y-0.5 focus:outline-none focus:ring-2 focus:ring-emerald-200"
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
          <div className="font-display text-sm font-bold leading-5 text-stone-900 line-clamp-2">{story.title}</div>
          <div className="mt-1.5 text-xs leading-5 text-stone-500 line-clamp-2">
            {story.description || '还没有简介，从第一章开始写吧。'}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[10px] text-stone-400">
            <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.genre || '长篇小说'}</span>
            {story.era && <span className="rounded bg-stone-100 px-1.5 py-0.5">{story.era}</span>}
          </div>
          {/* 企业级信息密度：章节/字数/更新时间（替代旧的低密度创建日期） */}
          <div className="mt-2.5 flex items-center gap-2 text-[10px] text-stone-400">
            <span className="inline-flex items-center gap-1">
              <FileText size={10} className="text-stone-300" />
              {story.chapter_count ?? 0} 章
            </span>
            <span className="text-stone-200">·</span>
            <span>{formatWords(story.total_words)}</span>
            <span className="text-stone-200">·</span>
            <span className="inline-flex items-center gap-1">
              <Clock3 size={10} className="text-stone-300" />
              {formatUpdated(story.last_updated)}
            </span>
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
          title="删除作品"
          aria-label="删除作品"
          className="rounded-md p-1.5 text-stone-500 hover:bg-red-50 hover:text-red-600"
        >
          <Trash2 size={12} />
        </button>
      </div>
    </motion.article>
  );
}

function NewBookCard({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="flex min-h-[166px] w-full flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-stone-200 bg-transparent p-4 text-stone-400 transition-colors hover:border-emerald-300 hover:bg-emerald-50/40 hover:text-emerald-600"
    >
      <span className="flex h-9 w-9 items-center justify-center rounded-full bg-stone-100">
        <Plus size={16} />
      </span>
      <span className="text-xs font-medium">新建作品</span>
    </button>
  );
}

// ─── 编辑书名弹窗 ─────────────────────────────────────

export function EditTitleModal({
  story,
  onClose,
  onSave,
}: {
  story: Story | null;
  onClose: () => void;
  onSave: (id: number, title: string, desc: string) => void;
}) {
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');

  useEffect(() => {
    if (story) {
      setTitle(story.title);
      setDesc(story.description ?? '');
    }
  }, [story]);

  if (!story) return null;

  const handleSubmit = () => {
    const t = title.trim();
    if (!t) return;
    onSave(story.id, t, desc.trim());
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/30 backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="animate-message-in w-full max-w-md rounded-xl border border-stone-200 bg-white p-5 shadow-2xl">
        <div className="flex items-center justify-between">
          <h3 className="font-display text-sm font-bold text-stone-800">编辑作品信息</h3>
          <button onClick={onClose} className="rounded-lg p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700">
            <X size={14} />
          </button>
        </div>
        <div className="mt-4 space-y-3">
          <div>
            <label className="text-xs font-medium text-stone-500">书名</label>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
              autoFocus
              className="mt-1 w-full rounded-lg border border-stone-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-400"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-stone-500">简介</label>
            <textarea
              value={desc}
              onChange={(e) => setDesc(e.target.value)}
              rows={3}
              className="mt-1 w-full resize-none rounded-lg border border-stone-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-400"
            />
          </div>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="ghost-button px-3.5 py-1.5 text-xs">取消</button>
          <button onClick={handleSubmit} className="brand-button px-4 py-1.5 text-xs">保存</button>
        </div>
      </div>
    </div>
  );
}
