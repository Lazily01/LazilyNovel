/**
 * 漫画图片 URL 工具。
 *
 * 生成侧（分镜 / 流式出图 / 单张重绘）随实验室「漫画工坊」下线，只留下 URL 拼装：
 * 书本封面与作品卡仍走 `/static/manga`（封面就是漫画出图目录里的一张）。
 * 所以 `models/manga.py`、`/static/manga` 静态挂载与缩略图端点都必须留着。
 */
export interface MangaImage {
  id: number;
  image_number: number;
  image_path: string;
  prompt: string | null;
}

/** 图片 URL：manga_outputs 相对路径 → /static/manga 静态挂载 */
export function mangaImageUrl(imagePath: string | null | undefined): string {
  if (!imagePath) return '';
  if (imagePath.startsWith('http')) return imagePath;
  if (imagePath.startsWith('/static/')) return imagePath;
  let rel = imagePath.replace(/^\/+/, '');
  if (rel.startsWith('manga_outputs/')) rel = rel.slice('manga_outputs/'.length);
  return `/static/manga/${rel}`;
}

/** 缩略图 URL：走 /static/manga/_thumb 动态缩略图（列表/书架用，省流量） */
export function mangaThumbUrl(
  imagePath: string | null | undefined,
  width: number,
  bust?: number | string,
): string | null {
  if (!imagePath) return null;
  let rel = imagePath;
  if (rel.startsWith('manga_outputs/')) rel = rel.slice('manga_outputs/'.length);
  rel = rel.replace(/^\/+/, '');
  const bustParam = bust ? `&v=${encodeURIComponent(String(bust))}` : '';
  return `/static/manga/_thumb/${rel}?w=${width}${bustParam}`;
}
