import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '../Sidebar';

describe('Sidebar product focus', () => {
  it('keeps the five primary sections', () => {
    render(<Sidebar active="home" onChange={vi.fn()} onOpenApiKey={vi.fn()} />);

    for (const label of ['工作台', '写作', '世界观', '实验室']) {
      expect(screen.getAllByRole('button', { name: label })).toHaveLength(1);
    }
    // 市场扫榜带「新」角标，用正则匹配
    expect(screen.getAllByRole('button', { name: /市场扫榜/ })).toHaveLength(1);
  });

  it('routes the story world entry through the world key', () => {
    const onChange = vi.fn();
    render(<Sidebar active="home" onChange={onChange} onOpenApiKey={vi.fn()} />);

    fireEvent.click(screen.getAllByRole('button', { name: '世界观' })[0]);
    expect(onChange).toHaveBeenCalledWith('world');
  });

  it('switches global skin cleanly when skin switcher callback is provided', () => {
    const onSkinChange = vi.fn();
    render(
      <Sidebar
        active="home"
        onChange={vi.fn()}
        onOpenApiKey={vi.fn()}
        skin="light"
        onSkinChange={onSkinChange}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '切换到夜读黑' }));
    expect(onSkinChange).toHaveBeenCalledWith('dark');
  });
});
