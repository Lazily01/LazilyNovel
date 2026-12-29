import { useEffect, useRef, useState } from 'react';
import DOMPurify from 'dompurify';
import { toast } from 'sonner';
import { Loader2, RotateCcw } from 'lucide-react';
import {
  listChapterRevisions,
  getChapterRevision,
  restoreChapterRevision,
  type Revision,
  type RevisionDetail,
} from '../../lib/api/chapters';
import { observeVersion } from './contentVersions';
import AppModal from '../shared/AppModal';
import PandaCompanion, { PopupProgress } from '../shared/PandaCompanion';
import ConfirmDialog from '../ConfirmDialog';

interface Props {
  chapterId: number;
  chapterTitle: string;
  onClose: () => void;
  beforeRestore?: () => Promise<boolean>;
  onRestore: (html: string) => void;
}

export default function RevisionHistoryPanel({ chapterId, chapterTitle, onClose, beforeRestore, onRestore }: Props) {
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<RevisionDetail | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const previewRun = useRef(0);

  useEffect(() => {
    let active = true;
    previewRun.current += 1;
    setLoading(true);
    setError('');
    setRevisions([]);
    setPreview(null);
    setPreviewLoading(false);
    setConfirming(false);
    listChapterRevisions(chapterId)
      .then((rows) => { if (active) setRevisions(rows); })
      .catch(() => { if (active) setError('加载版本历史失败，请重试。'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; previewRun.current += 1; };
  }, [chapterId, reload]);

  const handlePreview = async (rev: Revision) => {
    const run = ++previewRun.current;
    setPreview(null);
    setPreviewLoading(true);
    try {
      const detail = await getChapterRevision(chapterId, rev.id);
      if (run === previewRun.current) setPreview(detail);
    } catch {
      if (run === previewRun.current) toast.error('加载版本内容失败');
    } finally {
      if (run === previewRun.current) setPreviewLoading(false);
    }
  };

  const handleRestore = async () => {
    if (!preview || restoring || previewLoading) return;
    setRestoring(true);
    try {
      if (beforeRestore && !(await beforeRestore())) return;
      const res = await restoreChapterRevision(chapterId, preview.id);
      // 恢复是服务端写入：把新版本记进账本，否则恢复后的第一次自动保存会拿旧令牌误报冲突
      observeVersion(chapterId, res.content_version);
      onRestore(preview.novel_content ?? '');
      toast.success('已恢复到此版本');
      onClose();
    } catch {
      toast.error('恢复失败');
    } finally {
      setRestoring(false);
    }
  };

  const formatTime = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleString('zh-CN', {
      month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit',
    });
  };

  return (
    <>
      <AppModal title="历史版本" description={chapterTitle} onClose={onClose} variant="drawer" size="sm" closeDisabled={restoring} className="popup-history"
        footer={
          <div className="space-y-3">
            <p className="text-xs leading-6 text-stone-500">先查看版本内容，再决定是否恢复。</p>
            <button className="popup-primary w-full" disabled={!preview || previewLoading || restoring} onClick={() => setConfirming(true)}>
              {restoring ? <Loader2 size={14} className="animate-spin" /> : <RotateCcw size={14} />}恢复到此版本
            </button>
          </div>
        }
      >
        {loading ? <PopupProgress label="正在读取历史版本…" /> : error ? (
          <div className="p-6" role="alert"><p className="text-sm text-red-700">{error}</p><button className="popup-secondary mt-4" onClick={() => setReload((n) => n + 1)}>重新读取</button></div>
        ) : revisions.length === 0 ? (
          <PandaCompanion scene="welcome" title="之前的稿子，也会留着">暂无历史版本。保存章节后，这里会记录它的变化。</PandaCompanion>
        ) : (
          <div className="p-4 space-y-2">
            {revisions.map((rev) => (
              <button key={rev.id} disabled={restoring} aria-pressed={preview?.id === rev.id} onClick={() => void handlePreview(rev)}
                className={'w-full text-left px-3 py-3 rounded-lg border text-sm transition ' + (preview?.id === rev.id ? 'bg-[var(--popup-accent-soft)] border-[var(--popup-accent)]' : 'border-stone-200 hover:bg-stone-50')}
              >
                <div className="flex items-center justify-between gap-3"><span className="font-medium text-stone-700">{formatTime(rev.created_at)}</span><span className="text-xs text-stone-500">{rev.word_count} 字{rev.word_count === 0 ? ' · 空白版本' : ''}</span></div>
              </button>
            ))}
          </div>
        )}
        {previewLoading && <PopupProgress label="正在读取该版本…" />}
        {preview && !previewLoading && (
          <section aria-label="版本内容预览" className="border-t border-stone-200">
            <div className="px-6 py-3 text-xs text-stone-600">预览 · {preview.word_count} 字</div>
            <div className="px-6 pb-6 max-h-[260px] overflow-y-auto">
              {preview.novel_content ? <div className="prose prose-sm text-stone-700" dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(preview.novel_content) }} /> : <p className="text-sm text-stone-500">这个版本的正文为空。恢复前请确认。</p>}
            </div>
          </section>
        )}
      </AppModal>
      <ConfirmDialog open={confirming} title="恢复此版本？" message={preview?.word_count === 0 ? '这是空白版本。恢复后，当前章节正文会被清空。' : '恢复后，此版本的正文将替换当前章节正文。请确认已查看内容。'} confirmText="确认恢复" danger={preview?.word_count === 0} onCancel={() => setConfirming(false)} onConfirm={() => { setConfirming(false); void handleRestore(); }} />
    </>
  );
}
