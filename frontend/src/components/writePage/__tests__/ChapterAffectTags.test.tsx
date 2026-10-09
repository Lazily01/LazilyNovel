import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ChapterAffectTags from '../ChapterAffectTags';
import type { CurrentCharacter } from '../../../lib/api/writingContext';

function character(label: string, attitude: string): CurrentCharacter {
  return { name: '周航', summary: '', role_tag: '配角', profile_tags: ['冷漠'], observations_known: true,
    emotions: [{ label, evidence: `周航此时${label}。`, basis: 'explicit' }],
    attitudes: [{ target: '沈宁', label: attitude, evidence: `周航对沈宁显露${attitude}。`, basis: 'behavior' }] };
}

describe('本章人物情绪与态度', () => {
  it('切换章节数据后更新情绪、态度，保留独立的作者设定标签', () => {
    const view = render(<ChapterAffectTags character={character('紧张', '戒备')} />);
    fireEvent.click(screen.getByRole('button', { name: '周航 对沈宁：戒备，查看原句' }));
    expect(screen.getByText('周航对沈宁显露戒备。')).toBeInTheDocument();
    expect(screen.getByText('设定标签：冷漠')).toBeInTheDocument();
    view.rerender(<ChapterAffectTags character={character('放松', '关心')} />);
    expect(screen.queryByText('紧张')).not.toBeInTheDocument();
    expect(screen.queryByText('戒备')).not.toBeInTheDocument();
    expect(screen.queryByText('周航对沈宁显露戒备。')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '周航 本章情绪：放松，查看原句' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '周航 对沈宁：关心，查看原句' })).toBeInTheDocument();
    expect(screen.getByText('设定标签：冷漠')).toBeInTheDocument();
  });

  it('没有本章数据时不默认沿用任何情绪或友善态度', () => {
    render(<ChapterAffectTags character={{ name: '周航', summary: '', role_tag: '配角' }} />);
    expect(screen.getByText('本章情绪／态度尚未记录')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('同一人物对不同对象的态度独立展示，只显示各对象最后一条', () => {
    const value = character('平静', '戒备');
    value.attitudes!.push({ target: '沈宁', label: '关心', evidence: '给沈宁倒水。', basis: 'behavior' },
      { target: '老陈', label: '敌意', evidence: '对老陈举起拳头。', basis: 'behavior' });
    render(<ChapterAffectTags character={value} />);
    expect(screen.queryByRole('button', { name: /戒备/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /对沈宁：关心/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /对老陈：敌意/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /对老陈：敌意/ }));
    expect(screen.getByText('对老陈举起拳头。')).toBeInTheDocument();
  });

  it('区分旧记录未知、读完无标签，以及被校验拒绝的待复核状态', () => {
    const value: CurrentCharacter = { name: '周航', summary: '', observations_known: true, emotions: [], attitudes: [] };
    const view = render(<ChapterAffectTags character={value} />);
    expect(screen.getByText('本章暂无可用情绪／态度标签')).toBeInTheDocument();
    view.rerender(<ChapterAffectTags character={{ ...value, observations_known: false, observations_review_needed: true }} />);
    expect(screen.getByText('本章情绪／态度待复核')).toBeInTheDocument();
    expect(screen.queryByText('本章情绪／态度尚未记录')).not.toBeInTheDocument();
  });
});
