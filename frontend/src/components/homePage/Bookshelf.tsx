/**
 * 案头稿（原稿房作品库）：Bookshelf 案卷网格 + 单份案卷 + 新案卷 + EditTitleModal。
 * 概念：每部作品是一份插着书签的案卷——写了一半、随时抽出来续写。
 * 封面/重命名/导出/删除等行为全部向上抛事件，状态由 useStoryShelf 管理。
 * 样式层：write-hub-v2.css（由 WriteHubPage 引入）。
 */
import { useEffect, useRef, useState } from 'react';
import { Download, FileText, FileType, ImagePlus, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';
import { type Story } from '../../lib/api';
import { mangaThumbUrl } from '../../lib/api/manga';

function formatWords(n: number | undefined): string {
  if (!n) return '0 字';
  if (n >= 10000) return `${(n / 10000).toFixed(1)} 万字`;
  return `${n.toLocaleString()} 字`;
}

function formatUpdated(iso: string | undefined): string {
  if (!iso) return '尚未动笔';
  const d = new Date(iso);
  const now = new Date();
  const diffDays = Math.floor((now.getTime() - d.getTime()) / 86400000);
  if (diffDays <= 0) return '今天动过笔';
  if (diffDays === 1) return '昨天动过笔';
  if (diffDays < 7) return `${diffDays} 天前动过笔`;
  return `${d.toLocaleDateString('zh-CN')} 搁笔`;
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
    <div className="wr2-files">
      {stories.map((s, index) => (
        <ManuscriptFile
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
      <button onClick={onCreate} className="wr2-new">
        <span className="ic">
          <Plus size={15} />
        </span>
        开一份新案卷
      </button>
    </div>
  );
}

interface ManuscriptFileProps {
  story: Story;
  index: number;
  onClick: () => void;
  onAction: (kind: BookAction) => void;
  exporting: boolean;
}

function ManuscriptFile({ story, index, onClick, onAction, exporting }: ManuscriptFileProps) {
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  // 点击外部关闭导出菜单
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
    <article
      className="wr2-file"
      style={{ animationDelay: `${Math.min(index * 0.05, 0.3)}s` }}
    >
      <button onClick={onClick} className="block w-full text-left">
        <div className="wr2-file-row">
          {/* 封面：有图用图，无图压一个书名首字 */}
          <div className={`wr2-cover hv2-c${Math.abs(story.id) % 6}`}>
            <span className="wr2-bookmark" />
            {story.cover_image ? (
              <img src={mangaThumbUrl(story.cover_image, 480) ?? ''} alt="" loading="lazy" decoding="async" />
            ) : (
              <span className="wr2-cover-ch">{story.title.slice(0, 1)}</span>
            )}
          </div>

          <div className="wr2-file-info">
            <h3 className="wr2-file-t">{story.title}</h3>
            <p className="wr2-file-d">{story.description || '还没有简介，从第一章开始写吧。'}</p>
            <div className="wr2-tags">
              <span className="wr2-tag">{story.genre || '长篇小说'}</span>
              {story.era && <span className="wr2-tag">{story.era}</span>}
            </div>
            {/* 油墨小字：章节 · 字数 · 动笔时间 */}
            <div className="wr2-inkrow">
              <span>
                <b>{story.chapter_count ?? 0}</b> 章
              </span>
              <span className="dot">·</span>
              <span>{formatWords(story.total_words)}</span>
              <span className="dot">·</span>
              <span>{formatUpdated(story.last_updated)}</span>
            </div>
          </div>
        </div>
      </button>

      {/* 案卷工具条：封面 / 重命名 / 导出 / 删除 */}
      <div className="wr2-tools">
        <button className="wr2-tool edit" onClick={(e) => { e.stopPropagation(); onAction('cover'); }} title="上传封面" aria-label="上传封面">
          <ImagePlus size={13} />
        </button>
        <button className="wr2-tool edit" onClick={(e) => { e.stopPropagation(); onAction('edit'); }} title="重命名" aria-label="重命名">
          <Pencil size={13} />
        </button>
        <div className="relative" ref={menuRef}>
          <button
            className="wr2-tool export"
            onClick={(e) => {
              e.stopPropagation();
              setExportMenuOpen(!exportMenuOpen);
            }}
            disabled={exporting}
            title="导出"
            aria-label="导出"
          >
            {exporting ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />}
          </button>
          {exportMenuOpen && (
            <div className="wr2-menu">
              <button
                className="wr2-menu-item"
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export-md');
                }}
              >
                <FileText size={12} /> Markdown (.md)
              </button>
              <button
                className="wr2-menu-item"
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export-txt');
                }}
              >
                <FileType size={12} /> 纯文本 (.txt)
              </button>
              <button
                className="wr2-menu-item"
                onClick={(e) => {
                  e.stopPropagation();
                  setExportMenuOpen(false);
                  onAction('export');
                }}
              >
                <Download size={12} /> 备份包 (.zip)
              </button>
            </div>
          )}
        </div>
        <button className="wr2-tool danger" onClick={(e) => { e.stopPropagation(); onAction('delete'); }} title="删除作品" aria-label="删除作品">
          <Trash2 size={12} />
        </button>
      </div>
    </article>
  );
}

// ─── 编辑作品信息弹窗（hwz 骨架） ─────────────────────────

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
      className="hwz-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="hwz-panel" style={{ maxWidth: 440 }}>
        <div className="hwz-head">
          <div>
            <div className="hwz-step">案卷 · 修改著录</div>
            <div className="t">编辑作品信息</div>
          </div>
          <button className="hwz-x" onClick={onClose} aria-label="关闭">
            <X size={14} />
          </button>
        </div>
        <div className="hwz-body">
          <div className="wr2-fields">
            <div>
              <label className="hwz-label">书名</label>
              <input
                className="wr2-input"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
                autoFocus
              />
            </div>
            <div>
              <label className="hwz-label">简介</label>
              <textarea
                className="wr2-input"
                value={desc}
                onChange={(e) => setDesc(e.target.value)}
                rows={3}
              />
            </div>
          </div>
        </div>
        <div className="hwz-foot">
          <div className="flex justify-end gap-2">
            <button className="hv2-ghost text-xs" onClick={onClose}>取消</button>
            <button className="hv2-cta text-xs" style={{ width: 'auto' }} onClick={handleSubmit}>保存</button>
          </div>
        </div>
      </div>
    </div>
  );
}
