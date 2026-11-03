import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import PlanResultView from '../PlanResultView';

describe('PlanResultView', () => {
  it('shows the complete story before character details when planning preview exists', () => {
    render(
      <PlanResultView
        meta={{ length: '短篇', genre: '悬疑' }}
        outline={{
          title: '失声之城',
          style_note: '冷峻克制',
          premise: '短版开篇概要',
          bible: {
            full_story: '第一段完整故事。\n第二段完整故事。',
            protagonist: { name: '林策' },
          },
          outline: [{ volume: '正文', chapters: [{ name: '第七夜', summary: '开场' }] }],
        }}
      />,
    );

    expect(screen.getByRole('heading', { name: '完整故事' })).toBeTruthy();
    expect(screen.getByText('第一段完整故事。')).toBeTruthy();
    expect(screen.getByText('第二段完整故事。')).toBeTruthy();
    expect(screen.queryByText('短版开篇概要')).toBeNull();
  });

  it('keeps every planning material available after expanding the full plan', () => {
    render(
      <PlanResultView
        outline={{
          title: '失声之城',
          style_note: '冷峻克制',
          premise: '一句话承诺',
          bible: {
            full_story: '第一段完整故事。\n第二段完整故事。',
            core_conflict: '保住电台，还是保住记忆。',
            world_rules: ['钟声会吞噬记忆。'],
            protagonist: {
              name: '林策',
              desire: '找回妹妹。',
              fear: '妹妹已经被自己忘记。',
              speech: '说话很短。',
            },
            supporting_cast: [{
              name: '苏禾',
              role: '电台主播',
              function: '知道一部分真相。',
            }],
            foreshadowing_plan: [{
              seed: '失真的录音带',
              setup_chapter: 1,
              payoff_chapter: 7,
              payoff: '录音带证明林策主动删除了记忆。',
            }],
          },
          outline: [{
            volume: '第一卷',
            chapters: [
              { name: '第七夜', summary: '林策闯入电台。' },
              { name: '潮汐时刻', summary: '钟声开始倒放。' },
            ],
          }],
        }}
      />,
    );

    const expand = screen.getByRole('button', { name: /展开完整规划/ });
    fireEvent.click(expand);

    expect(expand.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('tab', { name: '完整故事' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: '故事圣经' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: '人物卡' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: '章节大纲' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: '伏笔账本' })).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '人物卡' }));
    expect(screen.getAllByText('苏禾').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('tab', { name: '章节大纲' }));
    expect(screen.getByText('潮汐时刻')).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '伏笔账本' }));
    expect(screen.getByText('失真的录音带')).toBeTruthy();
  });
});
