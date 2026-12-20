import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, RotateCcw, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { listTrashedStories, purgeStory, restoreStory, type Story } from '../../lib/api';

interface Props {
  open: boolean;
  onClose: () => void;
  onRestored: (story: Story) => void;
}

/** 回收站：删除的作品先放这里，可恢复；「彻底删除」才清库与文件。 */
export default function TrashDialog({ open, onClose, onRestored }: Props) {
  const [items, setItems] = useState<Story[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [confirmPurgeId, setConfirmPurgeId] = useState<number | null>(null);
  const loadedRef = useRef(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await listTrashedStories());
      loadedRef.current = true;
    } catch (err) {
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

  const handleRestore = async (story: Story) => {
    setBusyId(story.id);
    try {
      const restored = await restoreStory(story.id);
      setItems((prev) => prev.filter((item) => item.id !== story.id));
      onRestored(restored);
      toast.success(`《${story.title}》已恢复`);
    } catch (err) {
      toast.error('恢复失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setBusyId(null);
    }
  };

  const handlePurge = async (story: Story) => {
    setBusyId(story.id);
    try {
      const result = await purgeStory(story.id);
      if (!result.ok) throw new Error('删除未完成');
      setItems((prev) => prev.filter((item) => item.id !== story.id));
      setConfirmPurgeId(null);
      toast.success(`《${story.title}》已彻底删除`);
    } catch (err) {
      toast.error('彻底删除失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setBusyId(null);
    }
  };

  if (!open) return null;

  return (
    <AppModal title="回收站" description="删除的作品会先放在这里，可随时恢复；彻底删除后无法找回。" onClose={onClose} size="lg">
      {loading ? (
        <div className="flex items-center gap-2 py-8 text-sm text-[var(--c-text-2)]">
          <Loader2 size={14} className="animate-spin" /> 正在翻回收站…
        </div>
      ) : items.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--c-text-2)]">回收站是空的。</p>
      ) : (
        <ul className="divide-y divide-[var(--c-border)]">
          {items.map((story) => (
            <li key={story.id} className="flex items-center gap-3 py-3">
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-semibold text-[var(--c-text)]">{story.title}</div>
                <div className="mt-0.5 text-[11px] text-[var(--c-text-2)]">
                  {story.chapter_count ?? 0} 章 · {story.total_words ?? 0} 字 · 删除于 {story.deleted_at ? new Date(story.deleted_at).toLocaleString('zh-CN') : '—'}
                </div>
              </div>
              {confirmPurgeId === story.id ? (
                <div className="flex shrink-0 items-center gap-1.5">
                  <span className="text-[11px] text-red-600">彻底删除？</span>
                  <button type="button" className="popup-danger px-2 py-1 text-[11px]" disabled={busyId === story.id} onClick={() => void handlePurge(story)}>
                    确认
                  </button>
                  <button type="button" className="popup-secondary px-2 py-1 text-[11px]" onClick={() => setConfirmPurgeId(null)}>
                    取消
                  </button>
                </div>
              ) : (
                <div className="flex shrink-0 items-center gap-1.5">
                  <button type="button" className="popup-secondary flex items-center gap-1 px-2 py-1 text-[11px]" disabled={busyId === story.id} onClick={() => void handleRestore(story)}>
                    <RotateCcw size={12} /> 恢复
                  </button>
                  <button type="button" className="popup-secondary flex items-center gap-1 px-2 py-1 text-[11px] text-red-600" disabled={busyId === story.id} onClick={() => setConfirmPurgeId(story.id)}>
                    <Trash2 size={12} /> 彻底删除
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </AppModal>
  );
}
