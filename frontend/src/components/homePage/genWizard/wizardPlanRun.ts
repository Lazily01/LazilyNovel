/**
 * 一句话写书向导的规划运行器 —— 脱离 GenWizardModal 组件生命周期。
 *
 * 与市场扫榜 marketPlanRun 同构：组件只订阅快照，关闭/切换页面不中止流，
 * 重新打开向导或从首页「看进度」入口回来时能无缝接回字数与结果；
 * 用户主动点「取消」或发起全新需求时才中止并重置。
 */
import { genMaterialsStream, genOutlineStream, type GenOutlinePayload } from '../../../lib/api/chapters';
import { parseSseError } from '../../../lib/api/client';
import { saveStoryDraft, updateStoryDraft } from '../../../lib/api/storyDrafts';
import { extractJsonLoose } from '../../../lib/jsonRepair';
import { mergeInterviewBible } from '../../../lib/plan/bible';
import { LS_KEYS, lsGetString, lsSetString } from '../../../lib/persist';
import type { WizardOutline } from './types';

export type WizardRunPhase = 'idle' | 'running' | 'done' | 'error';
export type MaterialsStatus = 'idle' | 'running' | 'done' | 'failed';

export interface PlanPreview {
  title?: string;
  premise?: string;
  core_conflict?: string;
  people?: Array<{ name: string; role: string; goal: string }>;
  ruleCount?: number;
  chapters?: Array<{ name: string; summary: string }>;
}

// SSE 和恢复草稿走同一个校验入口，旧草稿没有预览字段时照常工作。
export function readPreview(value: unknown): PlanPreview {
  if (!value || typeof value !== 'object') return {};
  const data = value as PlanPreview;
  const result: PlanPreview = {};
  for (const key of ['title', 'premise', 'core_conflict'] as const) {
    if (typeof data[key] === 'string') result[key] = data[key];
  }
  if (typeof data.ruleCount === 'number') result.ruleCount = data.ruleCount;
  if (Array.isArray(data.people)) {
    result.people = data.people.filter(p => typeof p?.name === 'string'
      && typeof p.role === 'string' && typeof p.goal === 'string').slice(0, 3);
  }
  if (Array.isArray(data.chapters)) {
    result.chapters = data.chapters.filter(c => typeof c?.name === 'string'
      && typeof c.summary === 'string').slice(0, 3);
  }
  return result;
}

export interface WizardPlanSnapshot {
  phase: WizardRunPhase;
  startedAt: number;
  preview: PlanPreview;
  chars: number;
  progress: number;
  stage: string;
  stageLabel: string;
  jobId: number | null;
  outline: WizardOutline | null;
  error: string | null;
  mats: { dna: string; beats: string } | null;
  matsStatus: MaterialsStatus;
  matsLabel: string;
  matsStyle: { style: string; stylePackId: string } | null;
}

const STAGE_META: Record<string, { pct: number; label: string }> = {
  premise: { pct: 18, label: '正在定调故事前提（1/4）' },
  characters: { pct: 38, label: '正在设计核心人物卡（2/4）' },
  rules_audit: { pct: 62, label: '正在自检硬规则与矛盾（3/4）' },
  outline: { pct: 82, label: '正在生成首批章纲（4/4）' },
  saving: { pct: 95, label: '正在整理并保存方案' },
};

const IDLE: WizardPlanSnapshot = {
  phase: 'idle',
  startedAt: 0,
  preview: {},
  chars: 0,
  progress: 0,
  stage: '',
  stageLabel: '',
  jobId: null,
  outline: null,
  error: null,
  mats: null,
  matsStatus: 'idle',
  matsLabel: '',
  matsStyle: null,
};

let snapshot: WizardPlanSnapshot = IDLE;
let controller: AbortController | null = null;
let matsController: AbortController | null = null;
let matsRunSeq = 0;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function patch(next: Partial<WizardPlanSnapshot>) {
  snapshot = { ...snapshot, ...next };
  emit();
}

export function subscribeWizardPlanRun(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getWizardPlanRun(): WizardPlanSnapshot {
  return snapshot;
}

export function resetWizardPlanRun(): void {
  controller?.abort();
  controller = null;
  matsController?.abort();
  matsController = null;
  matsRunSeq += 1;
  if (snapshot.phase === 'idle' && !snapshot.outline && !snapshot.error) return;
  snapshot = IDLE;
  emit();
}

export function patchWizardOutline(nextOutline: WizardOutline): void {
  if (!snapshot.outline && snapshot.phase === 'idle') return;
  patch({ outline: nextOutline });
}

export function hydrateWizardPlanRun(outline: WizardOutline): void {
  patch({
    phase: 'done',
    progress: 100,
    outline,
    error: null,
  });
}

export interface StartWizardMaterialsArgs {
  outline: WizardOutline;
  style: string;
  stylePackId: string;
  platform: string;
  platformPackId: string;
}

export function startWizardMaterials({
  outline,
  style,
  stylePackId,
  platform,
  platformPackId,
}: StartWizardMaterialsArgs): void {
  const runId = ++matsRunSeq;
  matsController?.abort();
  const mCtrl = new AbortController();
  matsController = mCtrl;
  patch({
    mats: null,
    matsStatus: 'running',
    matsLabel: '开始生成创作材料',
    matsStyle: { style, stylePackId },
  });
  void (async () => {
    try {
      let dna = '';
      let beats = '';
      for await (const ev of genMaterialsStream({
        title: outline.title || '',
        bible: (outline.bible ?? {}) as object,
        style,
        platform,
        style_pack_id: stylePackId || undefined,
        platform_pack_id: platformPackId || undefined,
        outline: outline.outline,
        signal: mCtrl.signal,
      })) {
        if (matsRunSeq !== runId || mCtrl.signal.aborted) return null;
        if (ev.event === 'progress' && ev.data) {
          try {
            const p = JSON.parse(ev.data) as { label?: string };
            if (p.label) patch({ matsLabel: p.label });
          } catch {
            /* 进度文本解析失败不影响材料流 */
          }
        } else if (ev.event === 'done' && ev.data) {
          try {
            const d = JSON.parse(ev.data) as { dna?: string; beats?: string };
            dna = d.dna || '';
            beats = d.beats || '';
          } catch {
            /* done 载荷解析失败按无有效材料处理 */
          }
        } else if (ev.event === 'error') {
          throw new Error(parseSseError(ev.data, '材料生成失败'));
        }
      }
      if (matsRunSeq !== runId) return null;
      const next = dna.length > 100 && beats.length > 100 ? { dna, beats } : null;
      patch({ mats: next, matsStatus: next ? 'done' : 'failed' });
      return next;
    } catch {
      if (matsRunSeq === runId) {
        patch({ mats: null, matsStatus: 'failed' });
      }
      return null;
    }
  })();
}

export interface StartWizardPlanArgs {
  payload: Omit<GenOutlinePayload, 'signal'>;
  interview?: Record<string, string>;
  draftMeta: Record<string, unknown>;
  materialsArgs: Omit<StartWizardMaterialsArgs, 'outline'>;
  isModalMounted: () => boolean;
  onSuccessToast?: (outline: WizardOutline) => void;
  onErrorToast?: (msg: string) => void;
  onDraftReady?: () => void;
}

export async function startWizardPlanRun({
  payload,
  interview,
  draftMeta,
  materialsArgs,
  isModalMounted,
  onSuccessToast,
  onErrorToast,
  onDraftReady,
}: StartWizardPlanArgs): Promise<void> {
  controller?.abort();
  const ctrl = new AbortController();
  controller = ctrl;
  matsController?.abort();
  matsController = null;
  matsRunSeq += 1;

  let currentJobId: number | null = null;
  let lastLiveWrite = 0;

  patch({
    phase: 'running',
    startedAt: Date.now(),
    preview: {},
    chars: 0,
    progress: 0,
    stage: '',
    stageLabel: '',
    jobId: null,
    error: null,
    mats: null,
    matsStatus: 'idle',
    matsLabel: '',
  });

  const persistDraft = (extra: Record<string, unknown>) => {
    try {
      const live = extra.generating ? { startedAt: snapshot.startedAt, stage: snapshot.stage, preview: snapshot.preview } : {};
      localStorage.setItem(LS_KEYS.genWizardDraft, JSON.stringify({ ...draftMeta, ...live, ...extra }));
    } catch {
      /* 本地存储空间受限不阻塞主流程 */
    }
  };

  persistDraft({ generating: true, chars: 0, jobId: null });
  try {
    let acc = '';
    for await (const ev of genOutlineStream({ ...payload, signal: ctrl.signal })) {
      if (ctrl.signal.aborted) return;
      if (ev.event === 'job') {
        const id = Number(ev.data);
        if (Number.isSafeInteger(id) && id > 0) {
          currentJobId = id;
          patch({ jobId: id });
          persistDraft({ generating: true, chars: acc.length, jobId: id });
        }
      } else if (ev.event === 'stage' && ev.data) {
        const stageKey = ev.data.trim();
        const meta = STAGE_META[stageKey];
        if (meta) {
          patch({
            progress: Math.max(snapshot.progress, meta.pct),
            stage: stageKey,
            stageLabel: meta.label,
          });
          persistDraft({ generating: true, chars: acc.length, jobId: currentJobId });
        }
      } else if (ev.event === 'plan_preview' && ev.data) {
        // 只用于阅读，不能拼入最终 JSON，也不能因预览格式异常中断生成。
        try {
          const part = readPreview(JSON.parse(ev.data));
          patch({ preview: { ...snapshot.preview, ...part } });
          persistDraft({ generating: true, chars: acc.length, jobId: currentJobId });
        } catch { /* 继续等下一阶段和最终结果 */ }
      } else if (ev.event === 'audit') {
        // 服务端自检摘要事件，不计入正文 JSON
      } else if (ev.event === 'delta' && ev.data) {
        acc += ev.data;
        const nextProgress = Math.max(snapshot.progress, 10);
        patch({ chars: acc.length, progress: nextProgress });
        const now = Date.now();
        if (now - lastLiveWrite > 800) {
          lastLiveWrite = now;
          persistDraft({ generating: true, chars: acc.length, jobId: currentJobId });
        }
      } else if (ev.event === 'error') {
        throw new Error(parseSseError(ev.data));
      }
    }
    if (ctrl.signal.aborted) return;

    const data = mergeInterviewBible(
      extractJsonLoose(acc) as WizardOutline,
      interview,
    );
    // 旧版模型可能自行猜一个平台，按作者选择覆盖，空值表示不指定。
    if (data.bible) data.bible.platform = payload.platform?.trim() || '';
    patch({ progress: 95 });
    persistDraft({ outline: data, generating: false });

    try {
      const id = payload.previous_plan ? Number(lsGetString(LS_KEYS.genWizardDraftId)) : 0;
      const draft = {
        title: data.title || payload.prompt.slice(0, 12),
        payload: { ...draftMeta, outline: data },
      };
      const saved = id ? await updateStoryDraft(id, draft) : await saveStoryDraft({ kind: 'gen_wizard', ...draft });
      if (!ctrl.signal.aborted) lsSetString(LS_KEYS.genWizardDraftId, String(saved.id));
    } catch {
      /* 云存档失败不阻塞建书 */
    }

    if (ctrl.signal.aborted) return;
    patch({ outline: data, progress: 100, phase: 'done' });
    onDraftReady?.();
    if (!isModalMounted()) {
      onSuccessToast?.(data);
    } else {
      startWizardMaterials({ outline: data, ...materialsArgs });
    }
  } catch (err) {
    if ((err as Error)?.name === 'AbortError' || ctrl.signal.aborted) return;
    const msg = (err as Error)?.message || '生成失败，请稍后重试';
    patch({
      phase: snapshot.outline ? 'done' : 'error',
      error: msg,
    });
    onErrorToast?.(msg);
    if (!isModalMounted()) {
      persistDraft({ generating: false });
    }
  }
}
