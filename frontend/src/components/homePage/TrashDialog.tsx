import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CheckSquare, ChevronDown, ChevronRight, Loader2, RotateCcw, Search, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { listTrashedStories, purgeStory, restoreStory, type Story } from '../../lib/api';
import './trash-dialog.css';

interface Props {
  open: boolean;
  onClose: () => void;
  onRestored: (story: Story) => void;
}

type FilterKey = 'formal' | 'test' | 'all';

/** 识别明显的自动测试残留，把它们从正式手稿里隔离开，避免淹没用户真正删除的书。 */
export function isTestDraftTitle(title: string): boolean {
  return /^__E2E_|^__bible_probe|^【自动验收|^【批量验收|^【复测-|^【S\d复测】|体验稿\s*\d{8}/.test(title.trim());
}

function coverTone(id: number, test: boolean): string {
  if (test) return 'trash-cover-test';
  return `trash-cover-${(id % 4) + 1}`;
}

function formatWords(n?: number): string {
  const w = n ?? 0;
  return w >= 10_000 ? `${(w / 10_000).toFixed(1)} 万字` : `${w.toLocaleString('zh-CN')} 字`;
}

function formatDate(s?: string | null): string {
  if (!s) return '—';
  return s.slice(0, 10).replace(/-/g, '.');
}

/** 回收站：删除的作品先放这里，可恢复；「彻底删除」才清库与文件。 */
export default function TrashDialog({ open, onClose, onRestored }: Props) {
  const [items, setItems] = useState<Story[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [busyIds, setBusyIds] = useState<Set<number>>(new Set());
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterKey>('formal');
  const [checkMode, setCheckMode] = useState(false);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [confirmPurgeId, setConfirmPurgeId] = useState<number | null>(null);
  const [confirmBulk, setConfirmBulk] = useState(false);
  const [testOpen, setTestOpen] = useState(false);
  const loadedRef = useRef(false);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const list = await listTrashedStories();
      setItems(list);
      loadedRef.current = true;
      // 若回收站里全是测试草稿，直接落在「全部」避免首次打开看起来是空的
      if (list.length && list.every(s => isTestDraftTitle(s.title))) setFilter('all');
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '请稍后重试');
      toast.error('回收站读取失败', {
        description: err instanceof Error ? err.message : '请稍后重试',
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      loadedRef.current = false;
      return;
    }
    if (!loadedRef.current) void load();
  }, [open, load]);

  const formalCount = useMemo(() => items.filter(s => !isTestDraftTitle(s.title)).length, [items]);
  const testCount = items.length - formalCount;

  const matchesQuery = useCallback((s: Story) => {
    const q = query.trim().toLowerCase();
    return !q || s.title.toLowerCase().includes(q) || (s.genre ?? '').toLowerCase().includes(q);
  }, [query]);

  const filtered = useMemo(() => items.filter(s => {
    if (filter === 'formal' && isTestDraftTitle(s.title)) return false;
    if (filter === 'test' && !isTestDraftTitle(s.title)) return false;
    return matchesQuery(s);
  }), [items, filter, matchesQuery]);

  const markBusy = (ids: number[], on: boolean) => {
    setBusyIds(prev => {
      const next = new Set(prev);
      ids.forEach(id => (on ? next.add(id) : next.delete(id)));
      return next;
    });
  };

  const removeLocal = (ids: number[]) => {
    const idSet = new Set(ids);
    setItems(prev => prev.filter(s => !idSet.has(s.id)));
    setChecked(prev => {
      const next = new Set(prev);
      ids.forEach(id => next.delete(id));
      return next;
    });
  };

  const handleRestoreMany = async (targets: Story[]) => {
    if (!targets.length) return;
    markBusy(targets.map(s => s.id), true);
    let okCount = 0;
    for (const s of targets) {
      try {
        const restored = await restoreStory(s.id);
        removeLocal([s.id]);
        onRestored(restored);
        okCount++;
      } catch (err) {
        toast.error(`恢复《${s.title}》失败`, { description: err instanceof Error ? err.message : '' });
      }
    }
    if (okCount === 1) toast.success(`《${targets[0].title}》已恢复`);
    else if (okCount > 1) toast.success(`已恢复 ${okCount} 部作品`);
    markBusy(targets.map(s => s.id), false);
    setConfirmBulk(false);
  };

  const handlePurgeMany = async (targets: Story[]) => {
    if (!targets.length) return;
    markBusy(targets.map(s => s.id), true);
    let okCount = 0;
    for (const s of targets) {
      try {
        const result = await purgeStory(s.id);
        if (!result.ok) throw new Error('删除未完成');
        removeLocal([s.id]);
        okCount++;
      } catch (err) {
        toast.error(`删除《${s.title}》失败`, { description: err instanceof Error ? err.message : '' });
      }
    }
    if (okCount === 1) toast.success(`《${targets[0].title}》已彻底删除`);
    else if (okCount > 1) toast.success(`已永久删除 ${okCount} 部作品`);
    markBusy(targets.map(s => s.id), false);
    setConfirmPurgeId(null);
    setConfirmBulk(false);
  };

  const renderCard = (s: Story) => {
    const test = isTestDraftTitle(s.title);
    const unit = s.length_type === 'script' ? '集' : '章';
    const busy = busyIds.has(s.id);
    return (
      <div key={s.id} className={`trash-card${checked.has(s.id) ? ' selected' : ''}`}>
        {checkMode && (
          <input
            type="checkbox"
            className="trash-check"
            aria-label={`选择${s.title}`}
            checked={checked.has(s.id)}
            onChange={e => {
              setChecked(prev => {
                const next = new Set(prev);
                if (e.target.checked) next.add(s.id);
                else next.delete(s.id);
                return next;
              });
            }}
          />
        )}
        <div className={`trash-cover ${coverTone(s.id, test)}`} aria-hidden="true">
          {test ? '测' : s.title.slice(0, 1)}
        </div>
        <div className="trash-main">
          <div className="trash-name">
            <span className="trash-title-text">{s.title}</span>
            {s.genre && <span className="trash-pill">{s.genre}</span>}
            {test && <span className="trash-pill test">测试草稿</span>}
          </div>
          <div className="trash-meta">
            <span>{s.chapter_count ?? 0} {unit}</span>
            <span>{formatWords(s.total_words)}</span>
            <span>删于 {formatDate(s.deleted_at)}</span>
          </div>
        </div>
        {confirmPurgeId === s.id ? (
          <div className="trash-confirm-inline">
            <span>永久删除后无法恢复</span>
            <button type="button" className="popup-danger trash-btn-sm" disabled={busy} onClick={() => void handlePurgeMany([s])}>
              {busy ? <Loader2 size={12} className="animate-spin" /> : null}确认永久删除
            </button>
            <button type="button" className="popup-secondary trash-btn-sm" disabled={busy} onClick={() => setConfirmPurgeId(null)}>取消</button>
          </div>
        ) : (
          <div className="trash-actions">
            <button type="button" className="popup-primary trash-btn-sm" disabled={busy} onClick={() => void handleRestoreMany([s])}>
              {busy ? <Loader2 size={13} className="animate-spin" /> : <RotateCcw size={13} />}恢复
            </button>
            <button type="button" className="trash-danger-ghost" disabled={busy} onClick={() => { setConfirmPurgeId(s.id); setConfirmBulk(false); }}>
              <Trash2 size={13} />彻底删除
            </button>
          </div>
        )}
      </div>
    );
  };

  if (!open) return null;

  return (
    <AppModal
      title="回收站"
      description="手稿会先放在这里，章节和设定都完整保留；只有「彻底删除」才会清库且无法找回。"
      onClose={onClose}
      size="4xl"
      className="trash-modal"
      footer={(
        <div className="trash-foot">
          <span>回收站共 {items.length} 份手稿（正式作品 {formalCount} · 测试草稿 {testCount}）</span>
          <span>显示 {filtered.length} 份</span>
        </div>
      )}
    >
      <div className="trash-toolbar">
        <div className="trash-search">
          <Search size={15} />
          <input
            type="search"
            aria-label="搜索书名"
            placeholder="搜索书名、题材…"
            value={query}
            onChange={e => { setQuery(e.target.value); setConfirmPurgeId(null); }}
          />
        </div>
        <div className="trash-tabs" role="group" aria-label="回收站分类">
          <button type="button" className={filter === 'formal' ? 'on' : ''} onClick={() => { setFilter('formal'); setConfirmPurgeId(null); }}>
            正式作品 <span className="cnt">{formalCount}</span>
          </button>
          <button type="button" className={filter === 'test' ? 'on' : ''} onClick={() => { setFilter('test'); setConfirmPurgeId(null); }}>
            测试草稿 <span className="cnt">{testCount}</span>
          </button>
          <button type="button" className={filter === 'all' ? 'on' : ''} onClick={() => { setFilter('all'); setConfirmPurgeId(null); }}>
            全部 <span className="cnt">{items.length}</span>
          </button>
        </div>
        <button
          type="button"
          className={`popup-secondary trash-btn-sm${checkMode ? ' trash-toggle-on' : ''}`}
          onClick={() => {
            setCheckMode(v => !v);
            setChecked(new Set());
            setConfirmBulk(false);
          }}
        >
          <CheckSquare size={14} />{checkMode ? '退出批量' : '批量管理'}
        </button>
      </div>

      {checkMode && (
        <div className="trash-bulk-bar">
          <input
            type="checkbox"
            className="trash-check"
            aria-label="全选当前列表"
            checked={filtered.length > 0 && filtered.every(s => checked.has(s.id))}
            onChange={e => {
              if (e.target.checked) setChecked(new Set(filtered.map(s => s.id)));
              else setChecked(new Set());
              setConfirmBulk(false);
            }}
          />
          <span className="trash-bulk-info">已选 {checked.size} 项</span>
          <span style={{ flex: 1 }} />
          <button
            type="button"
            className="popup-secondary trash-btn-sm"
            disabled={!checked.size || busyIds.size > 0}
            onClick={() => void handleRestoreMany(items.filter(s => checked.has(s.id)))}
          >
            <RotateCcw size={13} />恢复所选
          </button>
          <button
            type="button"
            className="popup-danger trash-btn-sm"
            disabled={!checked.size || busyIds.size > 0}
            onClick={() => {
              if (!confirmBulk) { setConfirmBulk(true); return; }
              void handlePurgeMany(items.filter(s => checked.has(s.id)));
            }}
          >
            <Trash2 size={13} />{confirmBulk ? '确认永久删除所选（不可恢复）' : '永久删除所选'}
          </button>
        </div>
      )}

      {loading ? (
        <div className="trash-empty">
          <Loader2 size={16} className="animate-spin" /> 正在翻回收站…
        </div>
      ) : loadError ? (
        <div className="trash-empty">
          回收站读取失败（{loadError}）
          <button type="button" className="popup-secondary trash-btn-sm" onClick={() => void load()}>重新加载</button>
        </div>
      ) : items.length === 0 ? (
        <div className="trash-empty">回收站是空的。</div>
      ) : filtered.length === 0 ? (
        <div className="trash-empty">没有匹配的作品</div>
      ) : filter === 'all' && !query.trim() ? (
        <div className="trash-list">
          {formalCount > 0 ? (
            <>
              <div className="trash-group-head">正式作品 <span>{formalCount} 本</span></div>
              {items.filter(s => !isTestDraftTitle(s.title)).map(renderCard)}
            </>
          ) : (
            <div className="trash-empty" style={{ padding: '24px 0' }}>没有正式作品，下方为测试草稿。</div>
          )}
          {testCount > 0 && (
            <div className="trash-test-group">
              <div className="trash-test-head" onClick={() => setTestOpen(v => !v)}>
                {testOpen ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                <span className="t">自动测试残留与验收草稿</span>
                <span className="sub">{testCount} 份（__E2E_、__bible_probe、自动验收等）</span>
                <span style={{ flex: 1 }} />
                <button
                  type="button"
                  className="popup-secondary trash-btn-sm"
                  onClick={e => {
                    e.stopPropagation();
                    setCheckMode(true);
                    setTestOpen(true);
                    setChecked(new Set(items.filter(s => isTestDraftTitle(s.title)).map(s => s.id)));
                    setConfirmBulk(false);
                  }}
                >
                  勾选这些草稿
                </button>
              </div>
              {testOpen && <div className="trash-test-body">{items.filter(s => isTestDraftTitle(s.title)).map(renderCard)}</div>}
            </div>
          )}
        </div>
      ) : (
        <div className="trash-list">{filtered.map(renderCard)}</div>
      )}
    </AppModal>
  );
}
