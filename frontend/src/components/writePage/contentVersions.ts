/**
 * 各章正文「服务端版本」的本机账本（乐观锁令牌来源）。
 *
 * 保存正文时要带上「我这一版是服务端哪个版本」，服务端对不上就 409。版本号只有两个
 * 来源：服务端响应（保存后返回新版本）与章节列表加载（content_version 字段）。
 * 两边都可能先到，所以统一走 observeVersion，按**取大**记账——版本号单调递增，
 * 取大等价于取最新，且不会因为响应乱序把账本写小（写小 → 下一次保存必然误报 409）。
 *
 * 与 useChapterSwitch 的关系：只有它拿这个账本发 base_version。忘了 observe 的写入
 * 路径（AI 写正文、导入、修复）会让账本偏小 → 一次误报 409，用户点「保留我的版本」
 * 强制覆盖后账本被响应纠正，属于自愈失败，不会静默丢内容。
 */
const versions = new Map<number, number>();

/** 记下观测到的版本号（取大），返回是否真的推进了。 */
export function observeVersion(chapterId: number, version: number | null | undefined): boolean {
  if (typeof version !== 'number' || !Number.isFinite(version)) return false;
  const known = versions.get(chapterId);
  if (known !== undefined && known >= version) return false;
  versions.set(chapterId, version);
  return true;
}

/** 该章当前已知的服务端版本；从未观测到则 undefined（保存时按无条件覆盖处理）。 */
export function getVersion(chapterId: number): number | undefined {
  return versions.get(chapterId);
}

/** 从章节列表/详情整体记账。 */
export function observeChapters(chapters: ReadonlyArray<{ id: number; content_version?: number }>): void {
  for (const chapter of chapters) observeVersion(chapter.id, chapter.content_version);
}

/** 仅测试用：清空账本，避免用例间串味。 */
export function resetVersions(): void {
  versions.clear();
}
