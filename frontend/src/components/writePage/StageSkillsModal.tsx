/**
 * 分阶段纯提示词写作技能（Prompt-Only Skills）管理弹窗。
 * 仅允许纯文本写作指引按阶段（规划/起草/审稿/修稿）注入，自动剥离脚本与工具声明。
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, Plus, ShieldCheck, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { errorMessage } from '../../lib/errors';
import {
  getStorySkills,
  saveStorySkills,
  SKILL_STAGE_META,
  validatePromptSkill,
  type SkillStage,
  type WritingSkill,
} from '../../lib/api/writingSkills';

const ALL_STAGES: SkillStage[] = ['planning', 'drafting', 'review', 'refine'];

interface StageSkillsModalProps {
  storyId: number;
  onClose: () => void;
}

export default function StageSkillsModal({ storyId, onClose }: StageSkillsModalProps) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [skills, setSkills] = useState<WritingSkill[]>([]);
  const [draftName, setDraftName] = useState('');
  const [draftStages, setDraftStages] = useState<SkillStage[]>(['drafting']);
  const [draftMarkdown, setDraftMarkdown] = useState('');
  const [lastNotice, setLastNotice] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getStorySkills(storyId);
      setSkills(res.skills || []);
    } catch (err) {
      toast.error(errorMessage(err, '加载写作技能失败'));
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    void load();
  }, [load]);

  const toggleDraftStage = (stage: SkillStage) => {
    setDraftStages((prev) =>
      prev.includes(stage)
        ? (prev.length > 1 ? prev.filter((s) => s !== stage) : prev)
        : [...prev, stage],
    );
  };

  const persist = async (nextSkills: WritingSkill[], successMsg: string) => {
    setSaving(true);
    try {
      const res = await saveStorySkills(storyId, nextSkills);
      setSkills(res.skills || nextSkills);
      toast.success(successMsg);
    } catch (err) {
      toast.error(errorMessage(err, '保存写作技能失败'));
    } finally {
      setSaving(false);
    }
  };

  const handleValidateAndAdd = async () => {
    if (!draftMarkdown.trim() || validating || saving) return;
    setValidating(true);
    setLastNotice('');
    try {
      const parsed = await validatePromptSkill(storyId, {
        markdown: draftMarkdown,
        name: draftName.trim() || '自定义技能',
        stages: draftStages,
      });
      const notices: string[] = [];
      if (parsed.stripped_fields.length > 0) {
        notices.push(`已自动剥离不安全/可执行字段：${parsed.stripped_fields.join('、')}`);
      }
      if (parsed.truncated) {
        notices.push('内容超过 2400 字上限，已自动截断');
      }
      setLastNotice(notices.join('；'));
      const next: WritingSkill[] = [
        ...skills,
        {
          id: parsed.id,
          name: parsed.name,
          description: parsed.description,
          stages: parsed.stages,
          content: parsed.content,
          enabled: true,
        },
      ];
      await persist(next, `已挂载技能「${parsed.name}」`);
      setDraftName('');
      setDraftMarkdown('');
    } catch (err) {
      toast.error(errorMessage(err, '校验技能失败'));
    } finally {
      setValidating(false);
    }
  };

  const handleToggleEnabled = (id: string) => {
    const next = skills.map((s) => (s.id === id ? { ...s, enabled: !s.enabled } : s));
    void persist(next, '已更新技能状态');
  };

  const handleToggleStage = (id: string, stage: SkillStage) => {
    const next = skills.map((s) => {
      if (s.id !== id) return s;
      const stages = s.stages.includes(stage)
        ? (s.stages.length > 1 ? s.stages.filter((x) => x !== stage) : s.stages)
        : [...s.stages, stage];
      return { ...s, stages };
    });
    void persist(next, '已更新生效阶段');
  };

  const handleDelete = (id: string) => {
    const next = skills.filter((s) => s.id !== id);
    void persist(next, '已移除该技能');
  };

  return (
    <AppModal
      title="分阶段写作技能"
      description="仅支持纯文本提示词（自动剥离脚本与工具声明），按规划 / 起草 / 审稿 / 修稿阶段隔离注入"
      onClose={onClose}
      size="2xl"
    >
      <div className="space-y-4">
        <div className="flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-3 py-2 text-[11.5px] text-[var(--c-text-soft)]">
          <ShieldCheck size={14} className="shrink-0 text-[var(--c-brand)]" />
          <span>安全边界：技能仅影响该阶段的写作技法或核查清单，不可执行命令，不可推翻已发生事实与避让边界。</span>
        </div>

        {/* 已挂载技能列表 */}
        <div className="space-y-2">
          <div className="flex items-center justify-between text-[12px] font-semibold text-[var(--c-text)]">
            <span>已挂载技能（{skills.length}/8）</span>
          </div>
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-6 text-[12px] text-[var(--c-text-mute)]">
              <Loader2 size={14} className="animate-spin" /> 正在读取技能列表…
            </div>
          ) : skills.length === 0 ? (
            <div className="rounded-lg border border-dashed border-[var(--c-border-strong)] bg-[var(--c-surface-soft)] px-3 py-5 text-center text-[12px] text-[var(--c-text-mute)]">
              尚未挂载任何分阶段技能。可在下方粘贴纯文本写作清单或 `SKILL.md` 添加。
            </div>
          ) : (
            <div className="space-y-2">
              {skills.map((skill) => (
                <div
                  key={skill.id}
                  className={`rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3 space-y-2 ${skill.enabled ? '' : 'opacity-60'}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-semibold text-[var(--c-text)] truncate">{skill.name}</div>
                      {skill.description && (
                        <div className="text-[11px] text-[var(--c-text-mute)] truncate">{skill.description}</div>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        disabled={saving}
                        className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                          skill.enabled
                            ? 'border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]'
                            : 'border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text-mute)]'
                        }`}
                        onClick={() => handleToggleEnabled(skill.id)}
                      >
                        {skill.enabled ? '启用中' : '已停用'}
                      </button>
                      <button
                        type="button"
                        disabled={saving}
                        aria-label={`移除技能 ${skill.name}`}
                        className="rounded-md p-1 text-[var(--c-text-mute)] hover:bg-rose-50 hover:text-rose-600 transition"
                        onClick={() => handleDelete(skill.id)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {ALL_STAGES.map((stage) => {
                      const active = skill.stages.includes(stage);
                      return (
                        <button
                          key={stage}
                          type="button"
                          disabled={saving}
                          title={SKILL_STAGE_META[stage].hint}
                          className={`rounded px-2 py-0.5 text-[11px] border transition ${
                            active
                              ? 'border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)] font-medium'
                              : 'border-[var(--c-border)] bg-transparent text-[var(--c-text-mute)] hover:text-[var(--c-text)]'
                          }`}
                          onClick={() => handleToggleStage(skill.id, stage)}
                        >
                          {SKILL_STAGE_META[stage].label}
                        </button>
                      );
                    })}
                  </div>

                  <pre className="max-h-24 overflow-y-auto whitespace-pre-wrap rounded bg-[var(--c-surface-soft)] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--c-text-soft)] font-sans">
                    {skill.content}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 新增技能 */}
        {skills.length < 8 && (
          <div className="space-y-2.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3">
            <div className="text-[12px] font-semibold text-[var(--c-text)]">添加纯提示词技能</div>
            <div className="grid gap-2 sm:grid-cols-2">
              <input
                type="text"
                maxLength={80}
                value={draftName}
                onChange={(e) => setDraftName(e.target.value)}
                placeholder="技能名称（如：悬疑留白核查）"
                className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1.5 text-[12px] text-[var(--c-text)] outline-none focus:border-[var(--c-brand)]"
              />
              <div className="flex flex-wrap items-center gap-1.5">
                {ALL_STAGES.map((stage) => {
                  const active = draftStages.includes(stage);
                  return (
                    <button
                      key={stage}
                      type="button"
                      title={SKILL_STAGE_META[stage].hint}
                      className={`rounded px-2 py-1 text-[11px] border transition ${
                        active
                          ? 'border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)] font-medium'
                          : 'border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-mute)]'
                      }`}
                      onClick={() => toggleDraftStage(stage)}
                    >
                      {SKILL_STAGE_META[stage].label}
                    </button>
                  );
                })}
              </div>
            </div>
            <textarea
              rows={4}
              value={draftMarkdown}
              onChange={(e) => setDraftMarkdown(e.target.value)}
              placeholder={'可直接粘贴纯文本要点，或带 YAML frontmatter 的 SKILL.md，例如：\n---\nname: 伏笔与数字核查\nstages: review\n---\n核对每条新线索是否和前文日期、编号一致。'}
              className="w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-2 text-[12px] leading-relaxed text-[var(--c-text)] outline-none focus:border-[var(--c-brand)] resize-y"
            />
            {lastNotice && (
              <div className="rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800">
                {lastNotice}
              </div>
            )}
            <div className="flex justify-end">
              <button
                type="button"
                disabled={!draftMarkdown.trim() || validating || saving}
                onClick={() => void handleValidateAndAdd()}
                className="inline-flex items-center gap-1.5 rounded-md bg-[var(--c-brand)] px-3 py-1.5 text-[12px] font-semibold text-[#fdfcf7] transition hover:bg-[var(--c-brand-hover)] disabled:opacity-45"
              >
                {validating || saving ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />}
                校验并挂载
              </button>
            </div>
          </div>
        )}
      </div>
    </AppModal>
  );
}
