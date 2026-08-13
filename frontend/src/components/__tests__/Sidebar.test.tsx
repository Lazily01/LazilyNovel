import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from '../Sidebar';

describe('Sidebar product focus', () => {
  it('keeps primary navigation to works / writing / story world', () => {
    render(<Sidebar active="home" onChange={vi.fn()} onOpenApiKey={vi.fn()} />);

    expect(screen.getAllByRole('button', { name: '作品' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: '长篇写作' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: '设定' })).toHaveLength(2);
    expect(screen.queryByRole('button', { name: '实验室' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '通用写作' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '漫画工坊' })).not.toBeInTheDocument();
  });

  it('routes the story world entry through the settings key', () => {
    const onChange = vi.fn();
    render(<Sidebar active="home" onChange={onChange} onOpenApiKey={vi.fn()} />);

    fireEvent.click(screen.getAllByRole('button', { name: '设定' })[0]);
    expect(onChange).toHaveBeenCalledWith('settings');
  });
});
