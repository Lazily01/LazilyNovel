import { describe, expect, it } from 'vitest';

import { mangaImageUrl, mangaThumbUrl } from '../../lib/api/manga';

describe('media URL helpers', () => {
  it('maps stored manga paths to the backend static mount', () => {
    expect(mangaImageUrl('manga_outputs/chapter_3/panel.png')).toBe(
      '/static/manga/chapter_3/panel.png',
    );
    expect(mangaImageUrl('chapter_3/panel.png')).toBe('/static/manga/chapter_3/panel.png');
  });

  it('preserves absolute URLs and existing static URLs', () => {
    expect(mangaImageUrl('https://cdn.example/panel.png')).toBe('https://cdn.example/panel.png');
    expect(mangaImageUrl('/static/manga/chapter_3/panel.png')).toBe(
      '/static/manga/chapter_3/panel.png',
    );
  });

  it('keeps thumbnail URLs on the thumbnail endpoint', () => {
    expect(mangaThumbUrl('manga_outputs/story_2/cover.png', 480)).toBe(
      '/static/manga/_thumb/story_2/cover.png?w=480',
    );
  });
});
