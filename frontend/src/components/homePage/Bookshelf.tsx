/**
 * 首页书架区：Bookshelf 容器 + BookshelfBook 单本书 + NewBookCard + EditTitleModal。
 * 全部状态由父组件管理（stories/exportingId/editing），本文件只渲染并向上抛事件。
 */
import { useEffect, useRef, useState } from 'react';
import { Download, FileText, FileType, ImagePlus, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';
import { mangaThumbUrl, type Story } from '../../api';

const BOOK_PALETTES = [
  { spine: '#1f2937', cover: 'linear-gradient(180deg,#1f2937,#374151)', accent: '#10b981' },
  { spine: '#7c2d12', cover: 'linear-gradient(180deg,#7c2d12,#9a3412)', accent: '#fbbf24' },
  { spine: '#1e3a8a', cover: 'linear-gradient(180deg,#1e3a8a,#1d4ed8)', accent: '#60a5fa' },
  { spine: '#365314', cover: 'linear-gradient(180deg,#365314,#4d7c0f)', accent: '#bef264' },
  { spine: '#581c87', cover: 'linear-gradient(180deg,#581c87,#7e22ce)', accent: '#e9d5ff' },
  { spine: '#7f1d1d', cover: 'linear-gradient(180deg,#7f1d1d,#b91c1c)', accent: '#fecaca' },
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
    <section className="surface p-5">
      <div className="flex items-center justify-between mb-4">
        <div>
          <div className="text-xs font-medium text-stone-500">我的作品</div>
          <div className="mt-1 text-sm text-stone-700">点击书脊即可继续创作</div>
        </div>
        <button onClick={onCreate} className="brand-button inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
          <Plus size={13} />
          新建
        </button>
      </div>

      <div className="relative">
        <div className="flex gap-3 overflow-x-auto pb-4 px-2" style={{ scrollPaddingLeft: '8px' }}>
          {stories.map((s) => (
            <BookshelfBook
              key={s.id}
              story={s}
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
        <div className="absolute left-0 right-0 bottom-1 h-2 rounded-sm bg-gradient-to-b from-stone-300 to-stone-400 shadow-md" />
      </div>
    </section>
  );
}

interface BookshelfBookProps {
  story: Story;
  onClick: () => void;
  onAction: (kind: BookAction) => void;
  exporting: boolean;
}

function BookshelfBook({ story, onClick, onAction, exporting }: BookshelfBookProps) {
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
    <article className="group relative w-[150px] h-[210px] shrink-0">
      <button
        onClick={onClick}
        className="book-spine relative block w-full h-full overflow-hidden text-left transition-transform duration-200 hover:-translate-y-2 hover:shadow-2xl"
        style={{ background: palette.cover }}
      >
        <div className="absolute inset-x-3 top-4 h-px opacity-60" style={{ background: palette.accent }} />
        <div className="absolute inset-x-3 top-6 h-px opacity-30" style={{ background: palette.accent }} />

        {story.cover_image && (
          <img
            src={mangaThumbUrl(story.cover_image, 480) ?? ''}
            alt=""
            className="absolute inset-x-3 bottom-12 top-12 w-[calc(100%-24px)] h-[calc(100%-96px)] object-cover rounded opacity-80"
            loading="lazy"
            decoding="async"
          />
        )}

        <div className="absolute inset-x-3 bottom-3 text-white">
          <div className="text-sm font-bold leading-tight line-clamp-2 drop-shadow-md">{story.title}</div>
          <div className="mt-1 text-[10px] opacity-70">
            {new Date(story.created_at).toLocaleDateString('zh-CN')}
          </div>
        </div>
      </button>

      <div className="absolute -bottom-1 left-1/2 -translate-x-1/2 translate-y-full opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto group-hover:translate-y-2 transition-all">
        <div className="flex items-center gap-0.5 px-1.5 py-1 rounded-full bg-white border border-stone-200 shadow-md">
          <button
            onClick={(e) => {
              e.stopPropagation();
              onAction('cover');
            }}
            title="上传封面"
            className="p-1.5 rounded-full text-stone-500 hover:bg-stone-100 hover:text-stone-900"
          >
            <ImagePlus size={12} />
          </button>
          <button
            onClick={(e) => {
              e.stopPropagation();
              onAction('edit');
            }}
            title="重命名"
            className="p-1.5 rounded-full text-stone-500 hover:bg-stone-100 hover:text-stone-900"
          >
            <Pencil size={12} />
          </button>
          {/* 导出下拉菜单 */}
          <div className="relative" ref={menuRef}>
            <button
              onClick={(e) => {
                e.stopPropagation();
                setExportMenuOpen(!exportMenuOpen);
              }}
              disabled={exporting}
              title="导出"
              className="p-1.5 rounded-full text-stone-500 hover:bg-stone-100 hover:text-stone-900 disabled:opacity-40"
            >
              {exporting ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />}
            </button>
            {exportMenuOpen && (
              <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 w-36 py-1 rounded-lg bg-white border border-stone-200 shadow-lg z-50">
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    setExportMenuOpen(false);
                    onAction('export-md');
                  }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
                >
                  <FileText size={12} className="text-stone-400" />
                  Markdown (.md)
                </button>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    setExportMenuOpen(false);
                    onAction('export-txt');
                  }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
                >
                  <FileType size={12} className="text-stone-400" />
                  纯文本 (.txt)
                </button>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    setExportMenuOpen(false);
                    onAction('export');
                  }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-stone-700 hover:bg-stone-50"
                >
                  <Download size={12} className="text-stone-400" />
                  备份包 (.zip)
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
            className="p-1.5 rounded-full text-stone-500 hover:bg-rose-50 hover:text-rose-600"
          >
            <Trash2 size={12} />
          </button>
        </div>
      </div>
    </article>
  );
}

function NewBookCard({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="group w-[150px] h-[210px] shrink-0 rounded-md border-2 border-dashed border-stone-300 bg-stone-50 hover:bg-emerald-50 hover:border-emerald-400 transition-all flex flex-col items-center justify-center gap-2 text-stone-400 hover:text-emerald-600"
    >
      <div className="w-10 h-10 rounded-full bg-white border border-stone-200 group-hover:border-emerald-300 flex items-center justify-center transition-all">
        <Plus size={18} />
      </div>
      <span className="text-xs font-medium">新建作品</span>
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
