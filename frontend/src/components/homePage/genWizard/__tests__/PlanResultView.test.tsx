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

  it('splits a long single-paragraph story into readable short paragraphs', () => {
    const longSingle =
      '停电第七天城市死寂老徐靠修收音机换粮维持信心。他循信号摸进地下防空洞发现一台会用亡妻阿玲声音播报真实未来天气的旧机器。' +
      '机器每次播报都会加速自毁但第二天真的下了大雨让粮仓面临哄抢危机。粮仓看守人老陈认定机器是祸患反复催促老徐立刻关停。' +
      '第四章机器因播报过度进入二十四小时倒计时同时抢粮团伙通过无线电信号锁定了防空洞的具体位置。' +
      '小周带着军方封条与密钥赶到揭示机器是被弃用的军方气象项目，最终老徐手动播报引导整片街区安全撤离并在废墟上立起手摇发电机。';
    const { container } = render(
      <PlanResultView
        outline={{
          title: '电台回音',
          style_note: '冷峻克制',
          premise: '一句话承诺',
          bible: { full_story: longSingle },
          outline: [],
        }}
      />,
    );

    expect(container.querySelectorAll('.pr-prose p').length).toBeGreaterThanOrEqual(2);
  });

  it('exposes every planning tab directly without a hidden expand layer', () => {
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

    expect(screen.getByRole('tab', { name: /故事与主线/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /章节大纲/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /核心人物/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /伏笔账本/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /故事圣经/ })).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: /核心人物/ }));
    expect(screen.getAllByText('苏禾').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('tab', { name: /章节大纲/ }));
    expect(screen.getByText('潮汐时刻')).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: /伏笔账本/ }));
    expect(screen.getByText('失真的录音带')).toBeTruthy();
  });

  it('shows generated craft materials as direct tabs when available and hides them when empty', () => {
    const { rerender } = render(
      <PlanResultView
        outline={{
          title: '失声之城',
          style_note: '',
          premise: '一句话承诺',
          bible: { full_story: '第一段完整故事。' },
          outline: [],
        }}
        materials={{
          dna: '## 主角：林策\n- 核心恐惧：忘记妹妹',
          beats: '## 第一卷\n- 卷目标：找回妹妹',
        }}
      />,
    );

    expect(screen.getByRole('tab', { name: '角色DNA' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: '情绪节拍' })).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '角色DNA' }));
    expect(screen.getByText('核心恐惧：忘记妹妹')).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: '情绪节拍' }));
    expect(screen.getByText('卷目标：找回妹妹')).toBeTruthy();

    rerender(
      <PlanResultView
        outline={{ title: '失声之城', style_note: '', premise: '一句话承诺', outline: [] }}
        materials={{ dna: '', beats: '' }}
      />,
    );
    expect(screen.queryByRole('tab', { name: '角色DNA' })).toBeNull();
    expect(screen.queryByRole('tab', { name: '情绪节拍' })).toBeNull();
  });
});
