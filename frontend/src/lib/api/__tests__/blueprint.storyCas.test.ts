import { describe, expect, it, vi } from 'vitest';
import { saveChapterStory } from '../blueprint';
import { request } from '../client';

vi.mock('../client', () => ({ request: vi.fn() }));

describe('saveChapterStory API', () => {
  it('sends the blueprint version with the single-chapter edit', async () => {
    vi.mocked(request).mockResolvedValue({ ok: true, version: 4 });
    await saveChapterStory(131, 3, '作者故事', 3);
    expect(request).toHaveBeenCalledWith('/api/stories/131/blueprint/chapter-story', {
      method: 'PUT', body: { chapter: 3, story: '作者故事', base_version: 3 },
    });
  });
});
