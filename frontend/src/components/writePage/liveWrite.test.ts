/** 流式正文落编辑器的目标判定 —— 守卫「AI 写的章 vs 编辑器当前章」错位导致的数据损坏。 */
import { describe, expect, it } from 'vitest';
import { canPourDelta, resolveChapterId, shouldReloadAfterWrite } from './liveWrite';

const CHAPTERS = [
  { id: 101, chapter_number: 1 },
  { id: 104, chapter_number: 4 },
];

describe('resolveChapterId', () => {
  it('列表里有该章 → 返回 id', () => {
    expect(resolveChapterId(CHAPTERS, 4)).toBe(104);
  });

  it('列表里还没有该章（AI 刚建出来）→ null，不猜', () => {
    expect(resolveChapterId(CHAPTERS, 5)).toBeNull();
  });

  it('章号为空 → null', () => {
    expect(resolveChapterId(CHAPTERS, null)).toBeNull();
    expect(resolveChapterId(CHAPTERS, undefined)).toBeNull();
  });
});

describe('canPourDelta', () => {
  it('编辑器就在目标章 → 可以倒（正常路径）', () => {
    expect(canPourDelta(104, 104)).toBe(true);
  });

  it('目标章未知 → 不倒（否则内容归属脱钩，自动保存会写错章）', () => {
    expect(canPourDelta(null, 104)).toBe(false);
  });

  it('编辑器停在别的章 → 不倒（2026-09-22 第 4 章被第 5 章覆盖的根因）', () => {
    expect(canPourDelta(105, 104)).toBe(false);
  });
});

describe('shouldReloadAfterWrite', () => {
  it('正常写完、倒进的是当前章 → 不重载（编辑器已是成品）', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: true, streamChapterId: 104, editorChapterId: 104 }),
    ).toBe(false);
  });

  it('写入失败 → 重载（丢弃半截未落库正文）', () => {
    expect(
      shouldReloadAfterWrite({ failed: true, poured: true, streamChapterId: 104, editorChapterId: 104 }),
    ).toBe(true);
  });

  it('倒进去的内容不属于编辑器当前章 → 必须重载丢弃', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: true, streamChapterId: 105, editorChapterId: 104 }),
    ).toBe(true);
  });

  it('倒进去时目标章未知 → 也要重载（无从确认归属）', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: true, streamChapterId: null, editorChapterId: 104 }),
    ).toBe(true);
  });

  // 2026-09-22 用户实测的那条路径（原话：「它运行的时候我点了另一个章节，它就直接覆盖上去了」）：
  // AI 正在写第 5 章，作者中途点开第 7 章。
  it('运行中作者点了别的章 → 后续增量不倒进第 7 章', () => {
    expect(canPourDelta(105, 107)).toBe(false);
  });

  it('运行中切过章、且此前已经倒过一部分 → 写完必须丢弃重载（否则半截正文留在第 7 章里）', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: true, streamChapterId: 105, editorChapterId: 107 }),
    ).toBe(true);
  });

  it('运行中切过章、但一个增量都没倒过 → 编辑器干净，不需要重载', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: false, streamChapterId: 105, editorChapterId: 107 }),
    ).toBe(false);
  });

  it('压根没倒进去（目标章不在列表）→ 不需要重载，编辑器没被污染', () => {
    expect(
      shouldReloadAfterWrite({ failed: false, poured: false, streamChapterId: null, editorChapterId: 104 }),
    ).toBe(false);
  });
});
