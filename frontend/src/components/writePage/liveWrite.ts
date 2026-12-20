/**
 * 写引擎流式正文（SSE chapter_delta）落进编辑器时的目标判定。
 *
 * ## 为什么单独抽出来
 *
 * 2026-09-22 实测的数据损坏：作者在第 4 章上让 AI 写第 5 章，编辑器里流的却是第 5 章
 * 的正文，而界面/状态仍认为当前是第 4 章；随后一次自动保存把**第 5 章的正文写进了
 * 第 4 章**（同一本书里第 3 章一度整章变成第 4 章的内容，靠章节修订历史才救回来）。
 *
 * 触发条件很具体：**目标章还不存在于前端的章节列表里**（AI 刚建出来的那一章，
 * 列表要等工具完成事件才刷新）。此时 handleWriteStart 按章号查不到 id，
 * 原本的写法是「查不到就不切章」——但流的增量照样往当前编辑器里倒，
 * 于是内容与「当前章节」这个归属脱钩，自动保存就把它存错了地方。
 *
 * 这里的判据是纯函数，便于单测（见 liveWrite.test.ts）：它们是那条损坏路径的守卫。
 */

/** 章节列表项（只取判定需要的字段，避免与 Chapter 类型耦合）。 */
export interface ChapterRef {
  id: number;
  chapter_number: number;
}

/**
 * 按章号解析目标章节 id；不在列表里返回 null。
 *
 * 返回 null 不是错误——AI 可以在一次工具调用里新建下一章，而前端列表此刻还没刷新。
 */
export function resolveChapterId(
  chapters: readonly ChapterRef[],
  chapterNumber: number | null | undefined,
): number | null {
  if (chapterNumber == null) return null;
  const hit = chapters.find((c) => c.chapter_number === chapterNumber);
  return hit ? hit.id : null;
}

/**
 * 能不能把这段流式正文倒进编辑器。
 *
 * 两条都要满足：
 * - 目标章已知（否则不知道该倒进哪一章）；
 * - 编辑器当前显示的正是目标章（否则倒进去的内容会与编辑器归属脱钩，
 *   紧接着的自动保存就会把它存进当前章 —— 这就是那次的损坏路径）。
 */
export function canPourDelta(
  streamChapterId: number | null,
  editorChapterId: number,
): boolean {
  return streamChapterId != null && streamChapterId === editorChapterId;
}

/**
 * 一次流式写完之后，是否需要丢弃编辑器缓冲、强制从服务端重载。
 *
 * 需要的两种情况：
 * - 正文失败（半截未落库内容留在编辑器里）；
 * - 倒进去过的内容不属于编辑器当前所在章（内容归属错位）。
 */
export function shouldReloadAfterWrite(
  options: {
    failed: boolean;
    poured: boolean;
    streamChapterId: number | null;
    editorChapterId: number;
  },
): boolean {
  const { failed, poured, streamChapterId, editorChapterId } = options;
  if (failed) return true;
  if (!poured) return false;
  return streamChapterId == null || streamChapterId !== editorChapterId;
}
