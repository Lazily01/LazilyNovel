import { useState } from 'react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { saveMemoryCorrection, type MemoryFactCorrection, type MemoryCorrectionOptions } from '../../lib/api/graph';

interface Props {
  storyId: number;
  name: string;
  nameOptions?: string[];
  kind?: 'character' | 'foreshadowing';
  entityKey?: string;
  initialText?: string;
  initialCorrection?: MemoryFactCorrection;
  chapterId?: number | null;
  chapterNumber?: number | null;
  sourceDigest?: string;
  onClose: () => void;
  onSaved: () => void;
}

export default function MemoryCorrectionEditor({ storyId, name, nameOptions, kind = 'character', entityKey,
  initialText = '', initialCorrection, chapterId, chapterNumber, sourceDigest, onClose, onSaved }: Props) {
  const [selectedName, setSelectedName] = useState(name);
  const activeName = selectedName.trim() || name;
  const canScopeChapter = kind === 'character' && !!chapterId && !!sourceDigest;
  const [scope, setScope] = useState<'chapter' | 'story'>(initialCorrection?.scope === 'story' || !canScopeChapter ? 'story' : 'chapter');
  const [field, setField] = useState<'state' | 'emotion' | 'attitude'>(
    initialCorrection?.field === 'emotion' || initialCorrection?.field === 'attitude' ? initialCorrection.field : 'state');
  const [target, setTarget] = useState(initialCorrection?.target ?? '');
  const [draft, setDraft] = useState(initialCorrection?.corrected_text ?? initialText);
  const [note, setNote] = useState(initialCorrection?.author_note ?? '');
  const [clear, setClear] = useState(initialCorrection?.operation === 'clear');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const tagField = scope === 'chapter' && field !== 'state';
  const canSave = !saving && (clear && tagField || !!draft.trim())
    && (scope !== 'chapter' || canScopeChapter) && (scope !== 'chapter' || field !== 'attitude' || !!target.trim());

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true); setError('');
    const options: MemoryCorrectionOptions = {
      scope, field: kind === 'foreshadowing' ? 'foreshadowing' : scope === 'story' ? 'profile' : field,
      ...(scope === 'chapter' ? { chapter_id: chapterId!, expected_source_digest: sourceDigest,
        target: field === 'attitude' ? target.trim() : '', operation: clear && tagField ? 'clear' : 'replace' } : {}),
      author_note: note.trim(), ...(initialCorrection?.id ? { supersedes_id: initialCorrection.id } : {}),
    };
    try {
      await saveMemoryCorrection(storyId, kind, entityKey ?? activeName, clear && tagField ? '' : draft.trim(), options);
      toast.success(scope === 'chapter' ? `已纠正第 ${chapterNumber ?? ''} 章记忆` : '已保存作者固定设定');
      onSaved(); onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存失败，请重试');
    } finally { setSaving(false); }
  };

  return <AppModal title={`纠正记忆 · ${activeName}`} size="sm" onClose={onClose} closeDisabled={saving}
    description="作者纠正优先于模型推断，原文和原提取结果保持可查看。">
    <form onSubmit={(event) => void submit(event)} className="space-y-4 px-5 py-4 text-[13px]">
      {kind === 'character' && nameOptions && nameOptions.length > 0 && (
        <label className="block">关联角色
          <select
            aria-label="关联角色"
            value={activeName}
            disabled={saving}
            onChange={(event) => setSelectedName(event.target.value)}
            className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2"
          >
            {nameOptions.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
        </label>
      )}
      {kind === 'character' && <fieldset><legend className="mb-2 font-semibold">生效范围</legend>
        <div className="flex flex-wrap gap-3">
          <label className="flex items-center gap-2"><input type="radio" name="correction-scope" value="chapter"
            checked={scope === 'chapter'} disabled={!canScopeChapter || saving} onChange={() => setScope('chapter')} />仅本章 · 第 {chapterNumber ?? '当前'} 章</label>
          <label className="flex items-center gap-2"><input type="radio" name="correction-scope" value="story"
            checked={scope === 'story'} disabled={saving} onChange={() => setScope('story')} />全书 · 永久设定</label>
        </div>
      </fieldset>}
      {scope === 'chapter' && <label className="block">纠正内容<select className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2"
        value={field} disabled={saving} onChange={(event) => { setField(event.target.value as typeof field); setClear(false); }}>
        <option value="state">本章现状</option><option value="emotion">本章情绪</option><option value="attitude">对某人的态度</option>
      </select></label>}
      {scope === 'chapter' && field === 'attitude' && <label className="block">态度对象<input value={target} maxLength={200} required disabled={saving}
        onChange={(event) => setTarget(event.target.value)} placeholder="具体人物姓名或本章固定称呼"
        className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2" /></label>}
      <label className="block">{kind === 'foreshadowing' ? '正确的伏笔内容' : scope === 'story' ? '作者永久设定' : tagField ? '正确标签' : '正确的本章现状'}
        <textarea value={draft} onChange={(event) => setDraft(event.target.value)} rows={tagField ? 2 : 4}
          maxLength={tagField ? 20 : 2000} disabled={saving || clear && tagField}
          placeholder={tagField ? '例如：善意、戒备、平静' : scope === 'story' ? '长期有效的身份、性格或规则' : '只描述这一章的状态'}
          className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 leading-6" />
      </label>
      {tagField && <label className="flex items-center gap-2"><input type="checkbox" checked={clear} disabled={saving}
        onChange={(event) => setClear(event.target.checked)} />不采用这条自动标签</label>}
      <label className="block">作者说明 <span className="text-[var(--c-text-mute)]">（可选）</span><input value={note} maxLength={2000} disabled={saving}
        onChange={(event) => setNote(event.target.value)} className="mt-1 block w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2" /></label>
      <p className="text-[12px] leading-5 text-[var(--c-text-mute)]">{scope === 'chapter'
        ? '只纠正这一章；正文改变后需重新确认。后续章节允许状态和态度自然变化。'
        : kind === 'foreshadowing' ? '这条纠正对全书生效，可在记忆勘误中撤销。'
        : '作为作者固定规则使用，不将每章的临时情绪固定成全书人设。'}</p>
      {initialCorrection?.scope === 'legacy' && <p className="text-[12px] text-[var(--c-text-mute)]">原记录是旧版全书勘误。此次调整范围会保留原记录，撤销后可恢复。</p>}
      {error && <p role="alert" className="text-[var(--c-danger,#a03c32)]">{error}</p>}
      <div className="flex justify-end gap-2 border-t border-[var(--c-border)] pt-3"><button type="button" disabled={saving} onClick={onClose} className="ghost-button px-3 py-2">取消</button>
        <button type="submit" disabled={!canSave} className="brand-button px-4 py-2 disabled:opacity-50">{saving ? '保存中…' : '保存纠正'}</button></div>
    </form>
  </AppModal>;
}
