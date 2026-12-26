import { useCallback, useEffect, useRef, useState } from 'react';
import { History, Layers3, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import {
  getMemoryUpgradePlan, startMemoryUpgrade, getMemoryUpgradeTask, resumeMemoryUpgrade,
  listMemoryRevisions, getMemoryRevision, restoreMemoryRevision,
  type MemoryUpgradePlan, type MemoryRevision,
} from '../../lib/api/graph';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterNumber?: number | null;
  sourceDigest?: string;
  status?: string;
  showActions?: boolean;
  onChanged: () => void;
}
interface Snapshot {
  characters?: { name: string; appearance?: string }[];
  events?: { summary: string }[];
  foreshadowing?: { name: string; content?: string }[];
}

export default function MemoryUpgradePanel({ storyId, chapterId, chapterNumber, sourceDigest, status, showActions = true, onChanged }: Props) {
  const [open, setOpen] = useState<'upgrade' | 'history' | null>(null);
  const [plan, setPlan] = useState<MemoryUpgradePlan | null>(null);
  const [range, setRange] = useState<'chapter' | 'story'>('chapter');
  const [taskId, setTaskId] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState('');
  const [currentChapter, setCurrentChapter] = useState<number | null>(null);
  const [revisions, setRevisions] = useState<MemoryRevision[]>([]);
  const [selected, setSelected] = useState<MemoryRevision | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const requestRef = useRef(0);
  const viewRef = useRef(0);
  const pollingRef = useRef(false);

  const refreshPlan = useCallback(async () => {
    const token = ++requestRef.current;
    const next = await getMemoryUpgradePlan(storyId);
    if (token !== requestRef.current) return;
    setPlan(next);
    if (next.active_task) {
      setTaskId(next.active_task.task_id); setTaskStatus(next.active_task.status);
      setCurrentChapter(next.active_task.current_chapter);
    }
  }, [storyId]);

  useEffect(() => { return () => { requestRef.current += 1; viewRef.current += 1; }; }, []);
  useEffect(() => {
    if (open !== 'upgrade') return;
    setError('');
    void refreshPlan().catch((cause) => setError(cause instanceof Error ? cause.message : '升级计划读取失败'));
  }, [open, refreshPlan]);
  useEffect(() => {
    if (!taskId || taskStatus !== 'running') return;
    let alive = true;
    const timer = setInterval(async () => {
      if (pollingRef.current) return;
      pollingRef.current = true;
      try {
        const task = await getMemoryUpgradeTask(taskId);
        if (!alive) return;
        setTaskStatus(task.status); setCurrentChapter(task.current_chapter);
        if (task.status !== 'running') {
          await refreshPlan();
          if (alive) onChanged();
        }
      } catch (cause) {
        if (alive) setError(cause instanceof Error ? cause.message : '任务状态暂不可用，已完成结果仍保留');
      } finally { pollingRef.current = false; }
    }, 2500);
    return () => { alive = false; clearInterval(timer); };
  }, [taskId, taskStatus, refreshPlan, onChanged]);
  useEffect(() => {
    if (open !== 'history' || !chapterNumber) return;
    const token = ++viewRef.current;
    setError(''); setSelected(null); setSnapshot(null);
    void listMemoryRevisions(storyId, chapterNumber).then((data) => {
      if (token === viewRef.current) setRevisions(data.revisions);
    }).catch((cause) => { if (token === viewRef.current) setError(cause instanceof Error ? cause.message : '历史读取失败'); });
    return () => { viewRef.current += 1; };
  }, [open, storyId, chapterNumber]);

  const start = async () => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      if (taskStatus === 'paused') {
        const resumed = await resumeMemoryUpgrade(storyId);
        if (!resumed.ok) throw new Error(resumed.message || '任务状态已改变，请重新读取升级计划');
        setTaskStatus('running');
      } else {
        const result = await startMemoryUpgrade(storyId, range === 'chapter' && chapterId ? [chapterId] : undefined);
        if (result.started && result.task_id) { setTaskId(result.task_id); setTaskStatus('running'); }
        else toast(result.message ?? '无需升级');
      }
      await refreshPlan();
    } catch (cause) { setError(cause instanceof Error ? cause.message : '升级启动失败'); }
    finally { setBusy(false); }
  };
  const view = async (revision: MemoryRevision) => {
    const token = ++viewRef.current;
    setSelected(revision); setSnapshot(null); setError('');
    try {
      const result = await getMemoryRevision(storyId, revision.id);
      if (token === viewRef.current) setSnapshot(result.snapshot_json.fact_json as Snapshot);
    } catch (cause) { if (token === viewRef.current) setError(cause instanceof Error ? cause.message : '版本读取失败'); }
  };
  const restore = async () => {
    if (!selected || busy) return;
    setBusy(true); setError('');
    try {
      const result = await restoreMemoryRevision(storyId, selected.id);
      toast.success(result.legacy ? '已恢复旧版记忆，可继续升级' : '已恢复历史记忆');
      onChanged(); setOpen(null);
    } catch (cause) { setError(cause instanceof Error ? cause.message : '恢复失败，当前结果保持不变'); }
    finally { setBusy(false); }
  };
  // light = 分层抽取的正常结果（非关键章只跑主抽取），不是待升级状态
  const needsUpgrade = status && status !== 'current' && status !== 'missing' && status !== 'light';
  const label = status === 'legacy' ? '这份记忆来自旧版提取' : status === 'source_changed' ? '正文已变化，记忆需要更新' : '这份记忆的语义复核尚未完成';
  return <>
    {needsUpgrade && <div className="wp2-memory-upgrade-note">
      <strong>{label}</strong><p>升级会保留旧结果和作者纠正，成功章节不会重复提取。</p>
      <button type="button" className="text-[var(--c-brand)] underline" onClick={() => setOpen('upgrade')}>查看升级</button>
    </div>}
    {showActions && <div className="wp2-memory-history-entry">
      <button type="button" className="mem-flex" onClick={() => setOpen('upgrade')}>
        <Layers3 size={14} />记忆版本与升级
      </button>
      {chapterNumber != null && <button type="button" className="mem-flex" onClick={() => setOpen('history')}>
        <History size={14} />历史与恢复
      </button>}
    </div>}
    {open && <AppModal size="sm" title={open === 'upgrade' ? '升级旧版记忆' : `第 ${chapterNumber} 章 · 历史记忆`}
      onClose={() => setOpen(null)} closeDisabled={busy} description="原稿和作者纠正单独保留；历史恢复不调用生成模型。">
      <div className="space-y-4 px-5 py-4 text-[13px]">
        {open === 'upgrade' ? <>
          <p className="text-[var(--c-text-mute)]">旧结果先保存为历史版本；复核失败会保留付费候选，前文和正文未变化时重试只继续复核。</p>
          <label className="block">升级范围<select value={range} disabled={busy || taskStatus === 'running' || taskStatus === 'paused'}
            onChange={(event) => setRange(event.target.value as typeof range)} className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2">
            <option value="chapter" disabled={!chapterId}>仅当前章</option><option value="story">本书全部旧版章节</option>
          </select></label>
          {plan ? <p>本书有 {plan.upgrade_count} 章需要升级。</p> : <p role="status"><Loader2 size={14} className="inline animate-spin" /> 正在读取升级计划…</p>}
          {taskStatus && <p role="status">{taskStatus === 'running' ? `正在处理第 ${currentChapter ?? ''} 章` : taskStatus === 'paused' ? '任务已暂停，已完成结果保留' : taskStatus === 'completed' ? '升级任务已完成' : '部分章节待重试，已完成结果保留'}</p>}
          {error && <p role="alert" className="text-[var(--c-danger,#a03c32)]">{error}</p>}
          <div className="flex justify-end gap-2"><button type="button" onClick={() => setOpen(null)} disabled={busy} className="ghost-button px-3 py-2">关闭</button>
            <button type="button" onClick={() => void start()} disabled={busy || taskStatus === 'running' || !plan || plan.upgrade_count === 0 && taskStatus !== 'paused'} className="brand-button px-4 py-2 disabled:opacity-50">
              {busy ? '启动中…' : taskStatus === 'paused' ? '继续升级' : taskStatus === 'completed_with_errors' ? '重试待完成章节' : '开始升级'}</button></div>
        </> : <>
          {revisions.length === 0 && <p>本章暂无历史提取版本。</p>}
          <div className="space-y-2">{revisions.map((revision) => <button type="button" key={revision.id} onClick={() => void view(revision)}
            className="block w-full rounded-lg border border-[var(--c-border)] px-3 py-2 text-left">
            {revision.kind === 'candidate' ? '待复核候选' : '历史结果'} · {new Date(revision.created_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}
          </button>)}</div>
          {selected && <div className="space-y-2 rounded-lg border border-[var(--c-border)] p-3">
            {!snapshot ? <p role="status">正在读取结果…</p> : <>
              <h3 className="font-semibold">已保存的内容</h3>
              {Array.isArray(snapshot.characters) && snapshot.characters.slice(0, 12).map((character, index) => <p key={index}><strong>{character.name}</strong>{character.appearance ? ` · ${character.appearance}` : ''}</p>)}
              {Array.isArray(snapshot.foreshadowing) && snapshot.foreshadowing.slice(0, 5).map((item, index) => <p key={`f-${index}`}>线索：{item.name}</p>)}
              <p className="text-[var(--c-text-mute)]">{selected.kind === 'candidate' ? '这个候选尚未通过完整复核。请继续升级，复用已付费提取。' : selected.source_digest !== sourceDigest ? '正文已改变，此版本只供查看。' : '恢复会先保存当前结果，作者纠正继续保留。'}</p>
              <button type="button" onClick={() => void restore()} disabled={busy || selected.kind !== 'backup' || selected.source_digest !== sourceDigest}
                className="brand-button px-3 py-2 disabled:opacity-50">{busy ? '恢复中…' : '恢复此版本'}</button>
            </>}
          </div>}
          {error && <p role="alert" className="text-[var(--c-danger,#a03c32)]">{error}</p>}
        </>}
      </div>
    </AppModal>}
  </>;
}
