/** 建书访谈 → 一句话写书规划 的唯一交接数据。
 *
 * 访谈只负责补四项故事素材；篇幅/视角/读者/题材等已经在建书入口选好，
 * 这里原样带进规划弹窗，不允许在规划阶段重新解释一套。
 */
import type { StoryAudience, StoryPerspective } from '../api/stories';

export interface InterviewBrief {
  title: string;
  genre: string;
  audience: StoryAudience;
  lengthType: 'long' | 'short';
  perspective: StoryPerspective;
  plots: string[];
  moods: string[];
  era: string;
  interview: Record<string, string>;
  /** 来自建书访谈时可直接触发大纲推演，避免再跨一次冗余表单 */
  autoStart?: boolean;
}

export const AUDIENCE_LABEL: Record<StoryAudience, string> = {
  female: '女频',
  male: '男频',
  all: '全频',
};

export const PERSPECTIVE_LABEL: Record<StoryPerspective, string> = {
  first: '第一人称',
  third: '第三人称',
};

export function lengthLabel(lengthType: InterviewBrief['lengthType']): '长篇' | '短篇' {
  return lengthType === 'short' ? '短篇' : '长篇';
}

/** 规划弹窗的「一句话故事」：把已选标签和访谈四项写成人类可读的硬约束。 */
export function briefToWizardPrompt(brief: InterviewBrief): string {
  const lines = [
    `书名：${brief.title}`,
    `题材：${brief.genre}`,
    `读者：${AUDIENCE_LABEL[brief.audience]}`,
    `篇幅：${lengthLabel(brief.lengthType)}`,
    `视角：${PERSPECTIVE_LABEL[brief.perspective]}`,
  ];
  if (brief.plots.length) lines.push(`情节：${brief.plots.join('、')}`);
  if (brief.moods.length) lines.push(`情绪：${brief.moods.join('、')}`);
  if (brief.era) lines.push(`时空：${brief.era}`);

  const interview = brief.interview;
  const story = [
    ['主角', interview.protagonist],
    ['主角人称', interview.pronoun],
    ['动机', interview.motivation],
    ['核心冲突', interview.core_conflict],
    ['开场钩子', interview.opening_hook],
    ['代价', interview.cost],
    ['主题', interview.theme],
  ].filter(([, value]) => (value || '').trim());
  if (story.length) {
    lines.push('', '访谈已确定（必须遵循）：');
    for (const [label, value] of story) lines.push(`- ${label}：${value}`);
  }
  return lines.join('\n');
}
