/**
 * 首页控制台 · 历史建书区块：市场扫榜候选 / 一句话规划的创作快照。
 * 数据来自 /api/story-drafts(生成时自动存档)；未建书可回市场恢复，已建书直达写作页。
 */
import { useEffect, useState } from 'react';
import { BookOpenCheck, History as HistoryIcon } from 'lucide-react';
import { toast } from 'sonner';
import { getStory, listStoryDrafts, type StoryDraftItem, type StoryDraftKind } from '../../../lib/api';
import type { SidebarKey } from '../../../components/Sidebar';
import type { Story } from '../../../lib/api';

interface Props {
  onOpenStory: (story: Story) => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenGenWrite: () => void;
}

const KINDS: Array<{ key: '' | StoryDraftKind; label: string }> = [
  { key: '', label: '全部' },
  { key: 'market_candidates', label: '市场扫榜' },
  { key: 'gen_wizard', label: '一句话' },
];

function fmtTime(iso: string): string {
  try {
    const d = new Date(iso);
    const diff = Date.now() - d.getTime();
    const m = Math.floor(diff / 60000);
    if (m < 1) return '刚刚';
    if (m < 60) return `${m} 分钟前`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} 小时前`;
    return `${Math.floor(h / 24)} 天前`;
  } catch {
    return '';
  }
}

export default function HistoryBuild({ onOpenStory, onNavigate, onOpenGenWrite }: Props) {
  const [items, setItems] = useState<StoryDraftItem[] | null>(null);
  const [kind, setKind] = useState<'' | StoryDraftKind>('');
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    listStoryDrafts()
      .then(setItems)
      .catch(() => setItems([]));
  }, []);

  if (items === null || items.length === 0) return null;

  const filtered = kind ? items.filter((i) => i.kind === kind) : items;
  const visible = expanded ? filtered : filtered.slice(0, 3);
  if (visible.length === 0) return null;

  const goStory = async (id: number) => {
    try {
      const story = await getStory(id);
      onOpenStory(story);
    } catch {
      toast.error('作品不存在或已删除');
    }
  };

  return (
    <div className="hv2-tray" aria-label="历史建书">
      <div className="hv2-tray-head">
        <span className="hv2-tray-title">
          <HistoryIcon size={13} /> 历史建书
        </span>
        <div className="hv2-tray-chips">
          {KINDS.map((k) => (
            <span
              key={k.key || 'all'}
              className={`hv2-tray-chip${kind === k.key ? ' on' : ''}`}
              onClick={() => setKind(k.key)}
            >
              {k.label}
            </span>
          ))}
        </div>
      </div>

      {visible.map((d) => (
        <div key={d.id} className="hv2-tray-item">
          {d.kind === 'market_candidates' ? (
            <BookOpenCheck size={13} style={{ color: 'var(--c-brand-brown, #8a5a32)' }} />
          ) : (
            <BookOpenCheck size={13} className="text-emerald-600" />
          )}
          <span className="hv2-tray-label">《{d.title}》</span>
          <span className={`hv2-tray-tag ${d.status === 'created' ? 'done' : ''}`}>
            {d.kind === 'market_candidates' ? '扫榜' : '一句话'} ·{' '}
            {d.status === 'created' ? '已建书' : '待建书'}
          </span>
          <span className="hv2-tray-done">{fmtTime(d.updated_at)}</span>
          {d.status === 'created' && d.story_id ? (
            <button className="hv2-tray-btn" onClick={() => void goStory(d.story_id!)}>
              去写作
            </button>
          ) : d.kind === 'gen_wizard' ? (
            <button className="hv2-tray-btn" onClick={onOpenGenWrite}>
              打开向导
            </button>
          ) : (
            <button className="hv2-tray-btn" onClick={() => onNavigate('market')}>
              恢复候选
            </button>
          )}
        </div>
      ))}

      {filtered.length > 3 && (
        <div className="hv2-tray-more" onClick={() => setExpanded((v) => !v)}>
          {expanded ? '收起' : `查看全部(${filtered.length})`}
        </div>
      )}
    </div>
  );
}
