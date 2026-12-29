import { useEffect } from 'react';
import { create } from 'zustand';
import {
  generateShortOutline,
  generateStoryBranches,
  getV2ChapterState,
  saveShortOutline,
  type BranchCard,
  type ShortOutlineItem,
} from '../../lib/api/chapterV2';
import { errorMessage } from '../../lib/errors';

type Plan = {
  items: ShortOutlineItem[];
  guidance: string;
  upcoming_preview: string;
};
type Entry = Plan & {
  revision?: string;
  planSignature?: string;
  stale?: ShortOutlineItem[];
  staleGuidance?: string;
  busy?: '读取' | '保存' | '生成' | '推演';
  error?: string;
  branches?: BranchCard[];
  edit?: ShortOutlineItem[];
  instruction?: string;
};

const empty: Entry = { items: [], guidance: '', upcoming_preview: '' };
const usePlans = create<Record<string, Entry>>(() => ({}));
export const clearPlans = () => usePlans.setState({}, true);

// 两个入口只读写同一条记录。编辑草稿随章保留到确认或取消，迟到的响应不能写入另一章。
export function useChapterPlan(storyId: number, n: number, revision: string) {
  const key = storyId + ':' + n;
  const entry = usePlans((s) => s[key] ?? empty);
  const patch = (changes: Partial<Entry>) =>
    usePlans.setState((s) => ({ [key]: { ...(s[key] ?? empty), ...changes } }));

  async function run(busy: NonNullable<Entry['busy']>, job: () => Promise<Partial<Entry>>) {
    if (usePlans.getState()[key]?.busy) return;
    patch({ busy, error: undefined });
    const token = usePlans.getState()[key];
    try {
      const data = await job();
      if (usePlans.getState()[key] === token) patch({ ...data, busy: undefined });
    } catch (err) {
      if (usePlans.getState()[key] === token)
        patch({ busy: undefined, error: errorMessage(err, busy + '失败，请重试') });
    }
  }
  function read() {
    return run('读取', async () => {
      const state = await getV2ChapterState(storyId, n);
      return {
        revision,
        branches: undefined,
        planSignature: state.plan_signature,
        stale: state.stale_items,
        staleGuidance: state.stale_guidance,
        items: state.short_outline?.slice(0, 6) ?? [],
        guidance: state.guidance || '',
        upcoming_preview: state.upcoming_preview || '',
      };
    });
  }
  useEffect(() => {
    if (
      !entry.busy &&
      !entry.error &&
      entry.revision !== revision &&
      !entry.edit &&
      entry.instruction === undefined
    )
      void read();
  }, [key, revision, entry.revision, entry.busy, entry.error, entry.edit, entry.instruction]);

  const guidance = entry.instruction ?? entry.guidance;
  const save = (items: ShortOutlineItem[]) =>
    run('保存', async () => {
      const result = await saveShortOutline(storyId, n, {
        plan_signature: entry.planSignature,
        items: items.map((it) => ({ ...it, text: it.text.trim() })).filter((it) => it.text),
        guidance,
      });
      if (!result.ok) throw new Error('保存失败，请重试');
      return {
        stale: undefined,
        items: result.items,
        guidance: result.guidance,
        upcoming_preview: result.upcoming_preview,
        edit: undefined,
        instruction: undefined,
        branches: undefined,
      };
    });
  const generate = () =>
    run('生成', async () => {
      const result = await generateShortOutline(storyId, n, guidance.trim());
      if (!result.items?.length) throw new Error('没有生成有效细纲，请重试');
      return {
        stale: undefined,
        items: result.items.slice(0, 6),
        guidance: guidance.trim(),
        upcoming_preview: result.upcoming_preview || '',
        instruction: undefined,
        branches: undefined,
      };
    });
  const branch = () =>
    run('推演', async () => {
      const result = await generateStoryBranches(storyId, n, {
        guidance: guidance.trim(),
        avoid_labels: entry.branches?.map((b) => b.label) ?? [],
      });
      if (!result.branches?.length) throw new Error('没有可用走向，请重试');
      return { branches: result.branches };
    });
  return { entry, guidance, read, save, generate, branch, patch };
}

export function draftPlan(storyId: number, n: number) {
  const entry = usePlans.getState()[storyId + ':' + n];
  if (!entry?.revision || entry.busy || entry.error) throw new Error('请先打开细纲，确认已加载并保存成功');
  if (entry.edit || entry.instruction !== undefined || entry.branches)
    throw new Error('请先完成细纲编辑或确认走向');
  return { items: entry.items, guidance: entry.guidance, planSignature: entry.planSignature };
}
