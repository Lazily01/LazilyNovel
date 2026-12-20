/**
 * 角色 2 行说话毛病卡管理弹窗：记录说话习惯与 1~2 句典型台词样例，
 * 写正文时按出场人物轻量注入，打破“所有人说话一个腔调”。
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, Plus, Save, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { errorMessage } from '../../lib/errors';
import {
  getCharacterVoices,
  saveCharacterVoices,
  type CharacterVoiceItem,
} from '../../lib/api/chapterV2';

interface Props {
  storyId: number;
  onClose: () => void;
}

export default function CharacterVoiceModal({ storyId, onClose }: Props) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [voices, setVoices] = useState<CharacterVoiceItem[]>([]);
  const [newName, setNewName] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getCharacterVoices(storyId);
      setVoices(res.voices || []);
    } catch (err) {
      toast.error(errorMessage(err, '加载角色声线失败'));
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    void load();
  }, [load]);

  const updateRow = (idx: number, patch: Partial<CharacterVoiceItem>) => {
    setVoices((prev) => prev.map((v, i) => (i === idx ? { ...v, ...patch } : v)));
  };

  const handleAdd = () => {
    const trimmed = newName.trim();
    if (!trimmed) return;
    if (voices.some((v) => v.name === trimmed)) {
      toast.info('该角色已存在');
      return;
    }
    setVoices((prev) => [...prev, { name: trimmed, role: '', speech_habit: '', voice_sample: '' }]);
    setNewName('');
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await saveCharacterVoices(
        storyId,
        voices.map((v) => ({
          name: v.name.trim(),
          speech_habit: v.speech_habit.trim(),
          voice_sample: v.voice_sample.trim(),
        })),
      );
      toast.success('角色声线卡已保存，下次生成正文生效');
      onClose();
    } catch (err) {
      toast.error(errorMessage(err, '保存角色声线失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <AppModal
      title="角色声线卡"
      description="给每个主要角色留 2 行说话特征与典型台词，避免全员慢半拍打哑谜"
      onClose={onClose}
      size="2xl"
    >
      <div className="space-y-3">
        {loading ? (
          <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-[var(--c-text-mute)]">
            <Loader2 size={14} className="animate-spin" /> 正在读取角色声线…
          </div>
        ) : voices.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[var(--c-border-strong)] bg-[var(--c-surface-soft)] px-3 py-6 text-center text-[12px] text-[var(--c-text-mute)]">
            蓝图里暂时还没有角色，可在下方直接添加角色名并填写说话特征。
          </div>
        ) : (
          <div className="space-y-2.5 max-h-[52vh] overflow-y-auto pr-1">
            {voices.map((v, idx) => (
              <div key={`${v.name}-${idx}`} className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-[12.5px] font-semibold text-[var(--c-text)]">{v.name}</span>
                    {v.role && <span className="text-[11px] text-[var(--c-text-mute)]">{v.role}</span>}
                  </div>
                  <button
                    type="button"
                    aria-label={`移除声线 ${v.name}`}
                    className="rounded p-1 text-[var(--c-text-mute)] hover:bg-rose-50 hover:text-rose-600 transition"
                    onClick={() => setVoices((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
                <input
                  type="text"
                  maxLength={120}
                  value={v.speech_habit}
                  onChange={(e) => updateRow(idx, { speech_habit: e.target.value })}
                  placeholder="说话习惯（如：句短直给、爱反问、先岔开话题、爱报具体数字）"
                  className="w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-1.5 text-[12px] text-[var(--c-text)] outline-none focus:border-[var(--c-brand)]"
                />
                <input
                  type="text"
                  maxLength={120}
                  value={v.voice_sample}
                  onChange={(e) => updateRow(idx, { voice_sample: e.target.value })}
                  placeholder="典型台词样例（如：“账不对，差三块二，别跟我扯大局。”）"
                  className="w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-1.5 text-[12px] text-[var(--c-text)] outline-none focus:border-[var(--c-brand)]"
                />
              </div>
            ))}
          </div>
        )}

        <div className="flex items-center gap-2 pt-1">
          <input
            type="text"
            maxLength={40}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleAdd();
            }}
            placeholder="补录角色名…"
            className="flex-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-[12px] text-[var(--c-text)] outline-none focus:border-[var(--c-brand)]"
          />
          <button
            type="button"
            onClick={handleAdd}
            className="inline-flex items-center gap-1 rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--c-text-soft)] hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
          >
            <Plus size={12} /> 添加
          </button>
        </div>

        <div className="flex justify-end gap-2 pt-2 border-t border-[var(--c-border)]">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-[var(--c-border)] px-3 py-1.5 text-[12px] text-[var(--c-text-soft)] hover:bg-[var(--c-surface-soft)]"
          >
            取消
          </button>
          <button
            type="button"
            disabled={saving || loading}
            onClick={() => void handleSave()}
            className="inline-flex items-center gap-1.5 rounded-md bg-[var(--c-brand)] px-3.5 py-1.5 text-[12px] font-semibold text-[#fdfcf7] hover:bg-[var(--c-brand-hover)] disabled:opacity-45"
          >
            {saving ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />}
            保存声线
          </button>
        </div>
      </div>
    </AppModal>
  );
}
