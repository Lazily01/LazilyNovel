import { useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { importStoryPackage, type ImportProgress } from '../lib/api/importExport';
import type { Story } from '../lib/api';
import AppModal from './shared/AppModal';

interface Props {
  onClose: () => void;
  onRestored: (story: Story) => void;
}

export default function RestoreBackupDialog({ onClose, onRestored }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [takingLonger, setTakingLonger] = useState(false);
  const [progress, setProgress] = useState<ImportProgress | null>(null);
  const [error, setError] = useState('');
  const pending = useRef(false);

  useEffect(() => {
    if (!busy) { setTakingLonger(false); return; }
    const timer = window.setTimeout(() => setTakingLonger(true), 15_000);
    return () => window.clearTimeout(timer);
  }, [busy]);

  const restore = async () => {
    if (!file || pending.current) return;
    if (!file.name.toLowerCase().endsWith('.zip') || file.size === 0) {
      setError('请选择非空的 ZIP 作品备份包。');
      return;
    }
    pending.current = true;
    setBusy(true); setError('');
    setProgress({ loaded: 0, total: file.size, percent: 0, message: '正在上传备份…' });
    try {
      const story = await importStoryPackage(file, setProgress);
      onRestored(story);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '恢复失败，请稍后重试。');
    } finally {
      pending.current = false;
      setBusy(false); setProgress(null);
    }
  };

  return <AppModal
    title="恢复作品备份"
    description="选择从懒人写作导出的 ZIP 备份包，将恢复为一部新作品，现有作品保持原样。"
    size="lg" onClose={onClose} closeDisabled={busy} escapeDisabled={busy}
    footer={<div className="flex justify-end gap-3">
      <button className="popup-secondary" disabled={busy} onClick={onClose}>取消</button>
      <button className="popup-primary" disabled={busy || !file} onClick={() => void restore()}>
        {busy && <Loader2 size={15} className="animate-spin" aria-hidden="true" />}
        {busy ? '正在恢复…' : '恢复为新作品'}
      </button>
    </div>}
  >
    <div className="space-y-4 p-6">
      <label htmlFor="story-backup-file" className="block text-sm font-medium">作品备份包</label>
      <input id="story-backup-file" type="file" accept=".zip" disabled={busy}
        aria-describedby={error ? 'story-backup-error' : 'story-backup-note'} aria-invalid={Boolean(error)}
        className="w-full rounded-lg border border-[var(--c-border)] p-3 text-sm"
        onChange={(event) => { setFile(event.target.files?.[0] ?? null); setError(''); }} />
      <p id="story-backup-note" className="text-sm text-[var(--c-text-soft)]">
        包括正文、分卷、大纲、设定、作品记忆和历史稿。服务密钥、用量账单及运行中的任务不包含在作品包中。
        早期备份只恢复其中实际包含的数据。
      </p>
      {progress && <div role="status" aria-live="polite" className="text-sm">
        {takingLonger ? '作品较大，仍在恢复中，请保持窗口开启。' : progress.message}
        {progress.percent < 100 && <progress className="w-full" max={100} value={progress.percent} aria-label="备份上传进度" />}
      </div>}
      {error && <p id="story-backup-error" role="alert" className="text-sm text-[var(--c-danger)]">{error} 已选文件保留，可以重试。</p>}
    </div>
  </AppModal>;
}
