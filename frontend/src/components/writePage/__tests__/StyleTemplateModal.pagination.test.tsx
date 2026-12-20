import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import StyleTemplateModal from '../StyleTemplateModal';
import {
  listPromptTemplates,
  type PromptTemplateItem,
} from '../../../lib/api/promptTemplates';

vi.mock('../../../lib/api/promptTemplates', () => ({
  applyStoryStyleTemplate: vi.fn(),
  createPromptTemplate: vi.fn(),
  deletePromptTemplate: vi.fn(),
  favoritePromptTemplate: vi.fn(),
  listPromptTemplates: vi.fn(),
  publishPromptTemplate: vi.fn(),
  updatePromptTemplate: vi.fn(),
}));

function template(id: number, tags: string): PromptTemplateItem {
  return {
    id,
    name: `模板 ${id}`,
    description: `第 ${id} 个模板`,
    content: `模板 ${id} 内容`,
    tags,
    kind: 'official',
    creator_id: null,
    author_name: '官方',
    is_public: true,
    favorited: false,
    usage_count: 100 - id,
    created_at: '2026-10-30T00:00:00Z',
    updated_at: '2026-10-30T00:00:00Z',
  };
}

describe('文风模板分页与筛选', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listPromptTemplates).mockImplementation(async (scope) => {
      if (scope !== 'public') return [];
      return [
        template(1, '男频,长篇,懒懒推荐'),
        template(2, '女频,长篇'),
        template(3, '女频,短篇,懒懒推荐'),
        template(4, '男频,短篇'),
        template(5, '同人,长篇'),
        template(6, '双男主,长篇'),
        template(7, '男频,长篇'),
        template(8, '短剧,短剧'),
        { ...template(9, '流程模板,大纲'), name: '流程模板不应出现' },
      ];
    });
  });

  it('只显示文风模板，并支持分页和懒懒推荐筛选', async () => {
    render(<StyleTemplateModal storyId={1} currentTemplateId={null} onApplied={vi.fn()} onClose={vi.fn()} />);

    await screen.findByText('模板 1');
    expect(screen.queryByText('流程模板不应出现')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '2' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '2' }));
    expect(await screen.findByText('模板 7')).toBeInTheDocument();
    expect(screen.queryByText('模板 1')).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('模板类型'), { target: { value: '懒懒推荐' } });
    await waitFor(() => {
      expect(screen.getByText('模板 1')).toBeInTheDocument();
      expect(screen.getByText('模板 3')).toBeInTheDocument();
      expect(screen.queryByText('模板 2')).not.toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: '2' })).not.toBeInTheDocument();
  });
});
