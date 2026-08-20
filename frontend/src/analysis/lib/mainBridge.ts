/**
 * 主应用桥接：世界观（BrowserRouter 之外）改写窗口 URL 用。
 * 主应用是 URL 驱动状态机——改 URL + 触发 popstate 即可切回主应用并跳转。
 */
export function goPath(url: string) {
  window.history.pushState({}, '', url);
  window.dispatchEvent(new PopStateEvent('popstate'));
}

/** 跳转到写作页指定章节（主应用 /story/:id?chapter=N） */
export function goWriteChapter(storyId: number | string, chapter: number) {
  goPath(`/story/${storyId}?chapter=${chapter}`);
}
