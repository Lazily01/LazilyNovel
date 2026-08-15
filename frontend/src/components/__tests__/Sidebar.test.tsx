import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '../Sidebar';

describe('Sidebar product focus', () => {
  it('keeps the six primary sections', () => {
    render(<Sidebar active="home" onChange={vi.fn()} onOpenApiKey={vi.fn()} />);

    for (const label of ['工作台', '长篇写作', '短篇写作', '世界观', '实验室']) {
      expect(screen.getAllByRole('button', { name: label })).toHaveLength(2);
    }
    // 市场扫榜带「新」角标，用正则匹配
    expect(screen.getAllByRole('button', { name: /市场扫榜/ })).toHaveLength(2);
  });

  it('routes the story world entry through the world key', () => {
    const onChange = vi.fn();
    render(<Sidebar active="home" onChange={onChange} onOpenApiKey={vi.fn()} />);

    fireEvent.click(screen.getAllByRole('button', { name: '世界观' })[0]);
    expect(onChange).toHaveBeenCalledWith('world');
  });
});
