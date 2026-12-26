import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ChapterSceneSettings from '../ChapterSceneSettings';

describe('本章场景配对', () => {
  it('切换场景时同时切换时间、地点、环境和来源原句', () => {
    const locate = vi.fn();
    render(<ChapterSceneSettings onLocate={locate} setting={{ source: 'extraction', time: '', location: '', environment: '', scenes: [
      { time: '清晨', location: '河边', environment: '薄雾', time_evidence: '清晨，河边浮着薄雾。', location_evidence: '清晨，河边浮着薄雾。', environment_evidence: '清晨，河边浮着薄雾。' },
      { time: '傍晚', location: '车站', environment: '雨声', time_evidence: '傍晚，雨声响在车站棚顶。', location_evidence: '傍晚，雨声响在车站棚顶。', environment_evidence: '傍晚，雨声响在车站棚顶。' },
    ] }} />);
    expect(screen.getByText('傍晚')).toBeInTheDocument();
    expect(screen.getByText('雨声')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '片段 2' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: '原句' }));
    expect(screen.getAllByText('傍晚，雨声响在车站棚顶。')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: '片段 1' }));
    expect(screen.getByRole('button', { name: '原句' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByText('清晨')).toBeInTheDocument();
    expect(screen.getByText('河边')).toBeVisible();
    expect(screen.getByText('薄雾')).toBeInTheDocument();
    expect(screen.queryByText('雨声')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('原句'));
    expect(screen.getByText('清晨，河边浮着薄雾。')).toBeInTheDocument();
    expect(screen.queryByText('傍晚，雨声响在车站棚顶。')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '定位原文' }));
    expect(locate).toHaveBeenCalledWith('清晨，河边浮着薄雾。');
  });
});
