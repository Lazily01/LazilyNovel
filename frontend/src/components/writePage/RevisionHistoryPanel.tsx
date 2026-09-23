import { useEffect, useState } from 'react';
import DOMPurify from 'dompurify';
import { toast } from 'sonner';
import { Clock, Loader2, RotateCcw, X } from 'lucide-react';
import {
  listChapterRevisions,
  getChapterRevision,
  restoreChapterRevision,
  type Revision,
  type RevisionDetail,
} from '../../lib/api/chapters';
import { observeVersion } from './contentVersions';

interface Props {
  chapterId: number;
  chapterTitle: string;
  onClose: () => void;
  onRestore: (html: string) => void;
}

export default function RevisionHistoryPanel({ chapterId, chapterTitle, onClose, onRestore }: Props) {
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<RevisionDetail | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [restoring, setRestoring] = useState(false);

  useEffect(() => {
    listChapterRevisions(chapterId)
      .then(setRevisions)
      .catch(() => toast.error('加载版本历史失败'))
      .finally(() => setLoading(false));
  }, [chapterId]);

  const handlePreview = async (rev: Revision) => {
    setPreviewLoading(true);
    try {
      const detail = await getChapterRevision(chapterId, rev.id);
      setPreview(detail);
    } catch {
      toast.error('加载版本内容失败');
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleRestore = async () => {
    if (!preview || restoring) return;
    setRestoring(true);
    try {
      const res = await restoreChapterRevision(chapterId, preview.id);
      // 恢复是服务端写入：把新版本记进账本，否则恢复后的第一次自动保存会拿旧令牌误报冲突
      observeVersion(chapterId, res.content_version);
      if (preview.novel_content) {
        onRestore(preview.novel_content);
      }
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
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-black/20" onClick={onClose} />
      <div className="relative w-full max-w-md bg-white border-l border-stone-200 shadow-2xl flex flex-col h-full animate-slide-in-right">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-stone-200 shrink-0">
          <div className="flex items-center gap-2">
            <Clock size={16} className="text-stone-500" />
            <div>
              <div className="text-sm font-semibold text-stone-800">历史版本</div>
              <div className="text-[11px] text-stone-400">{chapterTitle}</div>
            </div>
          </div>
          <button onClick={onClose} className="text-stone-400 hover:text-stone-600">
            <X size={18} />
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto">
          {loading ? (
            <div className="flex items-center justify-center py-12">
              <Loader2 size={20} className="animate-spin text-stone-400" />
            </div>
          ) : revisions.length === 0 ? (
            <div className="text-center py-12 text-sm text-stone-400">
              暂无历史版本，保存章节后会自动记录
            </div>
          ) : (
            <div className="p-3 space-y-2">
              {revisions.map((rev) => (
                <button
                  key={rev.id}
                  onClick={() => handlePreview(rev)}
                  className={`w-full text-left px-3 py-2.5 rounded-lg transition text-sm ${
                    preview?.id === rev.id
                      ? 'bg-emerald-50 border border-emerald-200'
                      : 'hover:bg-stone-50 border border-transparent'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-stone-700">{formatTime(rev.created_at)}</span>
                    <span className="text-[11px] text-stone-400">{rev.word_count} 字</span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Preview */}
        {previewLoading && (
          <div className="px-4 py-2 border-t border-stone-100">
            <Loader2 size={16} className="animate-spin text-stone-400" />
          </div>
        )}
        {preview && !previewLoading && (
          <div className="border-t border-stone-200">
            <div className="px-4 py-2 bg-stone-50 text-[11px] text-stone-500">
              预览 — {preview.word_count} 字
            </div>
            <div className="p-4 max-h-[200px] overflow-y-auto">
              <div
                className="prose prose-sm text-stone-700"
                dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(preview.novel_content || '(空内容)') }}  // L8：净化防 XSS
              />
            </div>
            <div className="px-4 pb-4">
              <button
                onClick={handleRestore}
                disabled={restoring}
                className="w-full flex items-center justify-center gap-2 py-2 rounded-lg bg-amber-50 border border-amber-200 text-amber-700 text-sm font-medium hover:bg-amber-100 transition disabled:opacity-50"
              >
                {restoring ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <RotateCcw size={14} />
                )}
                恢复到此版本
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}