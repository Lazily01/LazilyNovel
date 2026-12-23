/** 拍板页「生成全书规划」运行器 —— 脱离组件生命周期。
 *
 * 背景（2026-11 实测）：这个流是用户花 token 买的，此前挂在 CandidatesStep 上。
 * 切到别的页面 → 组件卸载 → useEffect cleanup 直接 abort → 流断、进度与结果全丢，
 * 回来只能从头重跑（再花一次钱）。
 *
 * 现在改成模块级单例：组件只订阅，卸载退订不中止；重进拍板页能接回
 * 正在跑的进度或已生成的结果。用户主动点「取消 / 改参数」才真正中止。
 */
import { extractJsonLoose } from '../../lib/jsonRepair';
import { parseSseError } from '../../lib/api/client';
import { genMaterialsStream, genOutlineStream, type GenOutlinePayload } from '../../lib/api/chapters';
import type { WizardOutline } from '../homePage/genWizard/types';

export type PlanRunPhase = 'idle' | 'running' | 'done' | 'error';

export interface PlanRunSnapshot {
  /** 这本书 + 这个候选的身份；换候选/换书时旧结果不串台 */
  key: string;
  phase: PlanRunPhase;
  label: string;
  chars: number;
  outline: WizardOutline | null;
  materials: { dna: string; beats: string } | null;
  error: string | null;
  startedAt: number;
}

const IDLE: PlanRunSnapshot = {
  key: '', phase: 'idle', label: '', chars: 0, outline: null, materials: null, error: null, startedAt: 0,
};

let snapshot: PlanRunSnapshot = IDLE;
let controller: AbortController | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function patch(next: Partial<PlanRunSnapshot>) {
  snapshot = { ...snapshot, ...next };
  emit();
}

export function subscribePlanRun(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function getPlanRun(): PlanRunSnapshot {
  return snapshot;
}

export function planRunKey(bookId: string, candidateTitle: string): string {
  return `${bookId}::${candidateTitle}`;
}

/** 把旧草稿里保存的规划灌进来（store 里已有同 key 的运行态时不覆盖）。 */
export function hydratePlanRun(
  key: string,
  outline: WizardOutline | null | undefined,
  materials?: { dna: string; beats: string } | null,
): void {
  if (!outline) return;
  if (snapshot.key === key && snapshot.phase !== 'idle') return;
  snapshot = {
    ...IDLE, key, phase: 'done', outline, materials: materials ?? null,
  };
  emit();
}

/** 主动中止并清空（取消 / 换候选 / 返回改参数）。 */
export function resetPlanRun(): void {
  controller?.abort();
  controller = null;
  if (snapshot.phase === 'idle' && snapshot.key === '') return;
  snapshot = IDLE;
  emit();
}

/** 只清显示、不中止（组件卸载时不用调；这里留给「返回改参数」之外的特殊场景）。 */
export function dismissPlanRun(): void {
  if (snapshot.phase === 'idle') return;
  snapshot = IDLE;
  emit();
}

export function patchPlanOutline(nextOutline: WizardOutline): void {
  if (!snapshot.outline && snapshot.phase === 'idle') return;
  patch({ outline: nextOutline });
}

export interface StartPlanRunOptions {
  key: string;
  payload: GenOutlinePayload;
  /** 结构校验：返回错误文案则视为失败 */
  validate: (outline: WizardOutline) => string | null;
  /** 把拍板参数固化进 outline.bible */
  finalize: (outline: WizardOutline) => WizardOutline;
  /** 材料阶段要带的文风（与大纲同源） */
  materialsStyle: { style: string; stylePackId: string };
  /** 成功落地：写本地/云草稿、埋 draftId 等（组件已卸载也会执行） */
  onDone?: (outline: WizardOutline) => void;
}

export async function startPlanRun(options: StartPlanRunOptions): Promise<void> {
  // 同一本书同一个候选正在跑：不重复起流（切页回来又点一次的情况）
  if (snapshot.phase === 'running' && snapshot.key === options.key) return;

  controller?.abort();
  const ctrl = new AbortController();
  controller = ctrl;
  patch({
    key: options.key, phase: 'running', label: '正在连接模型…', chars: 0,
    outline: null, materials: null, error: null, startedAt: Date.now(),
  });

  try {
    let acc = '';
    let firstToken = false;
    for await (const ev of genOutlineStream({ ...options.payload, signal: ctrl.signal })) {
      if (ctrl.signal.aborted) return;
      if (ev.event === 'stage' && ev.data) {
        const stageLabels: Record<string, string> = {
          premise: '第 1/4 步：定调与故事前提…',
          characters: '第 2/4 步：核心人物与关系…',
          rules_audit: '第 3/4 步：硬规则与矛盾自检…',
          outline: '第 4/4 步：编写首批章节大纲…',
        };
        const label = stageLabels[ev.data.trim()];
        if (label) patch({ label });
      } else if (ev.event === 'delta' && ev.data) {
        if (!firstToken) {
          firstToken = true;
          patch({ label: '正在生成全书规划（首 token 已到，无总量不显示百分比）' });
        }
        acc += ev.data;
        patch({ chars: acc.length });
      } else if (ev.event === 'error') {
        throw new Error(parseSseError(ev.data));
      }
    }
    if (ctrl.signal.aborted) return;

    const data = extractJsonLoose(acc) as WizardOutline;
    const issue = options.validate(data);
    if (issue) throw new Error(issue);

    const finalized = options.finalize(data);
    patch({ phase: 'done', label: '', outline: finalized });
    options.onDone?.(finalized);

    // 创作材料后台预生成（DNA+节拍表）：失败置空，建书时服务端兜底
    void (async () => {
      try {
        let dna = '';
        let beats = '';
        for await (const ev of genMaterialsStream({
          title: finalized.title || '',
          bible: (finalized.bible ?? {}) as object,
          style: options.materialsStyle.style,
          style_pack_id: options.materialsStyle.stylePackId,
          outline: finalized.outline,
          signal: ctrl.signal,
        })) {
          if (ctrl.signal.aborted) return;
          if (ev.event === 'done' && ev.data) {
            const parsed = JSON.parse(ev.data) as { dna?: string; beats?: string };
            dna = parsed.dna || '';
            beats = parsed.beats || '';
          }
        }
        if (!ctrl.signal.aborted) patch({ materials: { dna, beats } });
      } catch { /* 材料失败由服务端兜底 */ }
    })();
  } catch (err) {
    if (ctrl.signal.aborted) return;
    const message = err instanceof Error ? err.message : '生成失败，请稍后重试';
    patch({ phase: 'error', error: message, label: '' });
  } finally {
    if (controller === ctrl) controller = null;
  }
}
