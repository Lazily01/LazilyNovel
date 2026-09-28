import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useStoryNavigation } from '../useStoryNavigation';
import { listChapters, listStories, listVolumes } from '../../lib/api';

vi.mock('../../lib/api', () => ({
  listChapters: vi.fn(),
  listStories: vi.fn(),
  listVolumes: vi.fn(),
}));

function NavigationProbe() {
  const navigation = useStoryNavigation();
  const navigate = useNavigate();
  const location = useLocation();
  return (
    <>
      <output data-testid="path">{location.pathname}</output>
      <output data-testid="story-id">{navigation.story?.id ?? 'none'}</output>
      <output data-testid="chapter-ids">{navigation.chapters.map((chapter) => chapter.id).join(',')}</output>
      <output data-testid="selected-chapter-id">{navigation.currentChapter?.id ?? 'none'}</output>
      <button onClick={() => navigate('/story/2')}>打开第二本书的链接</button>
      <button onClick={() => navigation.goHome()}>返回首页</button>
      <button onClick={() => navigate('/story/1')}>重新打开第一本书的链接</button>
      <button onClick={() => navigate('/market')}>切到市场</button>
      <button onClick={() => navigation.setChapters([
        { id: 11, story_id: 1, chapter_number: 1, title: '第一章' },
        { id: 12, story_id: 1, chapter_number: 2, title: '第二章' },
        { id: 13, story_id: 1, chapter_number: 3, title: '第三章' },
      ] as Awaited<ReturnType<typeof listChapters>>)}>刷新到第三章</button>
      <button onClick={() => navigation.selectChapterById(13)}>选中第三章</button>
    </>
  );
}

describe('useStoryNavigation direct links', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listStories).mockResolvedValue([
      { id: 1, title: '第一本' },
      { id: 2, title: '第二本' },
    ] as Awaited<ReturnType<typeof listStories>>);
    vi.mocked(listChapters).mockResolvedValue([]);
    vi.mocked(listVolumes).mockResolvedValue([]);
  });

  it('loads the new story when its URL is opened after another story', async () => {
    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId('story-id')).toHaveTextContent('1'));
    fireEvent.click(screen.getByRole('button', { name: '打开第二本书的链接' }));

    await waitFor(() => expect(screen.getByTestId('story-id')).toHaveTextContent('2'));
  });

  it('selects a newly fetched chapter even when the selection request arrives after the list render', async () => {
    vi.mocked(listChapters).mockResolvedValue([
      { id: 11, story_id: 1, chapter_number: 1, title: '第一章' },
      { id: 12, story_id: 1, chapter_number: 2, title: '第二章' },
    ] as Awaited<ReturnType<typeof listChapters>>);
    render(<MemoryRouter initialEntries={['/story/1']}><NavigationProbe /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId('selected-chapter-id')).toHaveTextContent('12'));

    fireEvent.click(screen.getByRole('button', { name: '刷新到第三章' }));
    await waitFor(() => expect(screen.getByTestId('chapter-ids')).toHaveTextContent('11,12,13'));
    fireEvent.click(screen.getByRole('button', { name: '选中第三章' }));

    await waitFor(() => expect(screen.getByTestId('selected-chapter-id')).toHaveTextContent('13'));
  });

  it('does not reopen an old story after its delayed URL lookup finishes', async () => {
    let resolveFirst!: (stories: Awaited<ReturnType<typeof listStories>>) => void;
    vi.mocked(listStories).mockImplementationOnce(() => new Promise((resolve) => {
      resolveFirst = resolve;
    }));

    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '打开第二本书的链接' }));
    await waitFor(() => expect(screen.getByTestId('story-id')).toHaveTextContent('2'));

    await act(async () => {
      resolveFirst([
        { id: 1, title: '第一本' },
        { id: 2, title: '第二本' },
      ] as Awaited<ReturnType<typeof listStories>>);
    });
    expect(screen.getByTestId('story-id')).toHaveTextContent('2');
  });

  it('keeps the new story chapters when the old chapter request finishes last', async () => {
    let resolveFirstChapters!: (chapters: Awaited<ReturnType<typeof listChapters>>) => void;
    vi.mocked(listChapters).mockImplementation((storyId) => {
      if (storyId === 1) return new Promise((resolve) => {
        resolveFirstChapters = resolve;
      });
      return Promise.resolve([
        { id: 22, story_id: 2, chapter_number: 1, title: '新书首章' },
      ] as Awaited<ReturnType<typeof listChapters>>);
    });

    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );
    await waitFor(() => expect(listChapters).toHaveBeenCalledWith(1));

    fireEvent.click(screen.getByRole('button', { name: '打开第二本书的链接' }));
    await waitFor(() => expect(screen.getByTestId('chapter-ids')).toHaveTextContent('22'));
    await act(async () => {
      resolveFirstChapters([
        { id: 11, story_id: 1, chapter_number: 1, title: '旧书首章' },
      ] as Awaited<ReturnType<typeof listChapters>>);
    });

    expect(screen.getByTestId('story-id')).toHaveTextContent('2');
    expect(screen.getByTestId('chapter-ids')).toHaveTextContent('22');
  });

  it('restores the same story again after returning home', async () => {
    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByTestId('story-id')).toHaveTextContent('1'));

    fireEvent.click(screen.getByRole('button', { name: '返回首页' }));
    expect(screen.getByTestId('story-id')).toHaveTextContent('none');
    fireEvent.click(screen.getByRole('button', { name: '重新打开第一本书的链接' }));

    await waitFor(() => expect(screen.getByTestId('story-id')).toHaveTextContent('1'));
  });

  it('does not reopen a story after leaving its link before lookup finishes', async () => {
    let resolveStories!: (stories: Awaited<ReturnType<typeof listStories>>) => void;
    vi.mocked(listStories).mockImplementationOnce(() => new Promise((resolve) => {
      resolveStories = resolve;
    }));

    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: '切到市场' }));
    await act(async () => {
      resolveStories([{ id: 1, title: '第一本' }] as Awaited<ReturnType<typeof listStories>>);
    });

    expect(screen.getByTestId('path')).toHaveTextContent('/market');
    expect(screen.getByTestId('story-id')).toHaveTextContent('none');
  });

  it('does not redirect away from a page after leaving a pending workflow link', async () => {
    let resolveStories!: (stories: Awaited<ReturnType<typeof listStories>>) => void;
    vi.mocked(listStories).mockImplementationOnce(() => new Promise((resolve) => {
      resolveStories = resolve;
    }));

    render(
      <MemoryRouter initialEntries={['/workflow/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: '切到市场' }));
    await act(async () => {
      resolveStories([{ id: 1, title: '第一本' }] as Awaited<ReturnType<typeof listStories>>);
    });

    expect(screen.getByTestId('path')).toHaveTextContent('/market');
  });

  it('can reopen a story after leaving while its chapter request was pending', async () => {
    let resolveFirstChapters!: (chapters: Awaited<ReturnType<typeof listChapters>>) => void;
    vi.mocked(listChapters).mockImplementationOnce(() => new Promise((resolve) => {
      resolveFirstChapters = resolve;
    }));

    render(
      <MemoryRouter initialEntries={['/story/1']}>
        <NavigationProbe />
      </MemoryRouter>,
    );
    await waitFor(() => expect(listChapters).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: '切到市场' }));
    fireEvent.click(screen.getByRole('button', { name: '重新打开第一本书的链接' }));
    await waitFor(() => expect(listChapters).toHaveBeenCalledTimes(2));
    await act(async () => resolveFirstChapters([]));

    expect(screen.getByTestId('path')).toHaveTextContent('/story/1');
    expect(screen.getByTestId('story-id')).toHaveTextContent('1');
  });

  it('redirects a malformed story link instead of leaving it loading forever', async () => {
    render(
      <MemoryRouter initialEntries={['/story/1/extra']}>
        <NavigationProbe />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId('path').textContent).toBe('/'));
    expect(screen.getByTestId('story-id')).toHaveTextContent('none');
  });
});
