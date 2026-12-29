/**
 * 案头稿（原稿房作品库）：Bookshelf 案卷网格 + 单份案卷 + 新案卷 + EditTitleModal。
 * 概念：每部作品是一份插着书签的案卷——写了一半、随时抽出来续写。
 * 封面/重命名/导出/删除等行为全部向上抛事件，状态由 useStoryShelf 管理。
 * 样式层：write-hub-v2.css（由 WriteHubPage 引入）。
 */
import { useEffect, useState } from 'react';
import { DropdownMenu } from 'radix-ui';
import '../shared/app-modal.css';
import AppModal from '../shared/AppModal';
import { Download, FileText, FileType, Globe2, ImagePlus, Loader2, Pencil, Plus, Trash2 } from 'lucide-react';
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

type BookAction = 'edit' | 'export' | 'export-md' | 'export-txt' | 'delete' | 'cover' | 'world';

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
  onWorld?: (s: Story) => void;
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
  onWorld,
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
          showWorld={Boolean(onWorld)}
          onAction={(kind) => {
            if (kind === 'edit') onEdit(s);
            if (kind === 'delete') onDelete(s.id);
            if (kind === 'export') onExport(s);
            if (kind === 'export-md') onExportMd(s);
            if (kind === 'export-txt') onExportTxt(s);
            if (kind === 'cover') onCover(s.id);
            if (kind === 'world' && onWorld) onWorld(s);
          }}
        />
      ))}
      <button onClick={onCreate} className="wr2-new">
        <span className="ic">
          <Plus size={15} />
        </span>
        新建作品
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
  showWorld?: boolean;
}

function ManuscriptFile({ story, index, onClick, onAction, exporting, showWorld }: ManuscriptFileProps) {
  const [exportMenuOpen, setExportMenuOpen] = useState(false);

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
                <b>{story.chapter_count ?? 0}</b> {story.length_type === 'script' ? '集' : '章'}
              </span>
              <span className="dot">·</span>
              <span>{formatWords(story.total_words)}</span>
              <span className="dot">·</span>
              <span>{formatUpdated(story.last_updated)}</span>
            </div>
          </div>
        </div>
      </button>

      {/* 案卷工具条：世界观 / 封面 / 重命名 / 导出 / 删除 */}
      <div className="wr2-tools">
        {showWorld && (
          <button className="wr2-tool edit" onClick={(e) => { e.stopPropagation(); onAction('world'); }} title="进入世界观与设定集" aria-label="进入世界观与设定集">
            <Globe2 size={13} />
          </button>
        )}
        <button className="wr2-tool edit" onClick={(e) => { e.stopPropagation(); onAction('cover'); }} title="上传封面" aria-label="上传封面">
          <ImagePlus size={13} />
        </button>
        <button className="wr2-tool edit" onClick={(e) => { e.stopPropagation(); onAction('edit'); }} title="重命名" aria-label="重命名">
          <Pencil size={13} />
        </button>
        <DropdownMenu.Root open={exportMenuOpen} onOpenChange={setExportMenuOpen} modal={false}>
          <DropdownMenu.Trigger asChild>
            <button className="wr2-tool export" onClick={(e) => e.stopPropagation()} disabled={exporting} title="导出" aria-label="导出">
              {exporting ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />}
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content className="popup-export-menu" align="end" sideOffset={8} onClick={(e) => e.stopPropagation()} aria-label="导出作品" aria-labelledby={undefined}>
              <DropdownMenu.Item className="popup-menu-item" onSelect={() => onAction('export-md')}><FileText size={14} />Markdown (.md)</DropdownMenu.Item>
              <DropdownMenu.Item className="popup-menu-item" onSelect={() => onAction('export-txt')}><FileType size={14} />纯文本 (.txt)</DropdownMenu.Item>
              <DropdownMenu.Item className="popup-menu-item" onSelect={() => onAction('export')}><Download size={14} />备份包 (.zip)</DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
        <button className="wr2-tool danger" onClick={(e) => { e.stopPropagation(); onAction('delete'); }} title="移入回收站" aria-label="移入回收站">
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
    <AppModal title="编辑作品信息" description="修改书名与简介，正文和章节会保留。" onClose={onClose} size="sm" className="popup-edit-title"
      footer={<div className="flex justify-end gap-2"><button className="popup-secondary" onClick={onClose}>取消</button><button className="popup-primary" disabled={!title.trim()} onClick={handleSubmit}>保存</button></div>}
    >
        <div className="hwz-body">
          <div className="wr2-fields">
            <div>
              <label htmlFor="edit-story-title" className="hwz-label">书名（最多 120 字）</label>
              <input
                id="edit-story-title"
                maxLength={120}
                className="wr2-input"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
                autoFocus
              />
            </div>
            <div>
              <label htmlFor="edit-story-description" className="hwz-label">简介</label>
              <textarea
                id="edit-story-description"
                className="wr2-input"
                value={desc}
                onChange={(e) => setDesc(e.target.value)}
                rows={3}
              />
            </div>
          </div>
        </div>
    </AppModal>
  );
}
