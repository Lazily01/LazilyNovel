import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { parseAnalysisStoryId, useStoryNavigation } from '../useStoryNavigation';
import { listChapters, listStories, listVolumes } from '../../lib/api';

vi.mock('../../lib/api', () => ({
  listChapters: vi.fn(),
  listStories: vi.fn(),
  listVolumes: vi.fn(),
}));

function WorldNavProbe() {
  const nav = useStoryNavigation();
  const location = useLocation();
  return (
    <>
      <output data-testid="view">{nav.view}</output>
      <output data-testid="path">{`${location.pathname}${location.search}`}</output>
      <output data-testid="chapter-num">{nav.currentChapter?.chapter_number ?? 'none'}</output>
      <button onClick={() => nav.enterAnalysisDetail(191)}>默认世界观</button>
      <button onClick={() => nav.enterAnalysisDetail(191, 'style')}>文风页</button>
    </>
  );
}

describe('parseAnalysisStoryId', () => {
  it('extracts numeric story ids for unified analysis subroutes', () => {
    expect(parseAnalysisStoryId('/overview/191')).toBe(191);
    expect(parseAnalysisStoryId('/persons/42')).toBe(42);
    expect(parseAnalysisStoryId('/scenes/7')).toBe(7);
    expect(parseAnalysisStoryId('/style/7')).toBe(7);
    expect(parseAnalysisStoryId('/analysis/7')).toBe(7);
    expect(parseAnalysisStoryId('/foreshadowing/7')).toBe(7);
    expect(parseAnalysisStoryId('/world/7')).toBe(7);
  });

  it('rejects bookshelf, story writing, read jumps, and invalid paths', () => {
    expect(parseAnalysisStoryId('/world')).toBeNull();
    expect(parseAnalysisStoryId('/story/191')).toBeNull();
    expect(parseAnalysisStoryId('/read/191')).toBeNull();
    expect(parseAnalysisStoryId('/overview/191/extra')).toBeNull();
    expect(parseAnalysisStoryId('/unknown/191')).toBeNull();
  });
});

describe('useStoryNavigation worldview & read-jump integration', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listStories).mockResolvedValue([
      { id: 1, title: '测试书' },
    ] as Awaited<ReturnType<typeof listStories>>);
    vi.mocked(listChapters).mockResolvedValue([
      { id: 101, story_id: 1, chapter_number: 1, title: '第一章' },
      { id: 102, story_id: 1, chapter_number: 2, title: '第二章' },
    ] as Awaited<ReturnType<typeof listChapters>>);
    vi.mocked(listVolumes).mockResolvedValue([]);
  });

  it('recognizes restored analysis tabs and navigates by target tab', () => {
    render(
      <MemoryRouter initialEntries={['/scenes/191']}>
        <WorldNavProbe />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('view')).toHaveTextContent('analysis-detail');

    fireEvent.click(screen.getByRole('button', { name: '默认世界观' }));
    expect(screen.getByTestId('path')).toHaveTextContent('/overview/191');

    fireEvent.click(screen.getByRole('button', { name: '文风页' }));
    expect(screen.getByTestId('path')).toHaveTextContent('/style/191');
  });

  it('redirects /read/:id?chapter=N to /story/:id?chapter=N and opens requested chapter', async () => {
    render(
      <MemoryRouter initialEntries={['/read/1?chapter=2']}>
        <WorldNavProbe />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId('view')).toHaveTextContent('write'));
    await waitFor(() => expect(screen.getByTestId('chapter-num')).toHaveTextContent('2'));
    expect(screen.getByTestId('path')).toHaveTextContent('/story/1');
  });

  it('redirects Tauri /novel/:id/reading?chapter=N to /story/:id and opens requested chapter', async () => {
    render(
      <MemoryRouter initialEntries={['/novel/1/reading?chapter=2']}>
        <WorldNavProbe />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId('view')).toHaveTextContent('write'));
    await waitFor(() => expect(screen.getByTestId('chapter-num')).toHaveTextContent('2'));
  });
});
