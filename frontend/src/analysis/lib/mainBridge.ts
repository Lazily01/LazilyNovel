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

/**
 * 跳转到写作页并预填 AI 修复指令（复用 pendingChatGen 通道）。
 * WritePage 挂载时读取该任务：自动打开 AI 对话并作为首条消息发送，
 * 由对话 agent 调 rewrite_chapter 等工具完成修复——闭环不需要后端新端点。
 */
export function goFixWithAI(storyId: number | string, chapter: number, message: string) {
  try {
    localStorage.setItem('lazilynovel.pendingChatGen', JSON.stringify({
      storyId: Number(storyId),
      message,
    }));
  } catch {
    /* 存储失败降级为普通跳转，闭环退化为"跳原文" */
  }
  goWriteChapter(storyId, chapter);
}
