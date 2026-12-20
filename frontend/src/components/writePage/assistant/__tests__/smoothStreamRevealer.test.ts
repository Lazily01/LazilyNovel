import { describe, expect, it } from 'vitest';

import { createSmoothStreamRevealer } from '../smoothStream';

describe('createSmoothStreamRevealer', () => {
  it('不会把服务端整段回复立刻渲染，finish 后才对齐全文', async () => {
    const full = '程雾把最后一页手稿压在镇纸下，窗外的雨沿着瓦檐往后退。'.repeat(6);
    const rendered: string[] = [];
    const revealer = createSmoothStreamRevealer((text) => rendered.push(text));

    revealer.setTarget(full);
    await new Promise((resolve) => setTimeout(resolve, 80));

    const partial = rendered.at(-1) ?? '';
    expect(partial.length).toBeGreaterThan(0);
    expect(partial.length).toBeLessThan(full.length);

    await revealer.finish(full);
    expect(rendered.at(-1)).toBe(full);
    revealer.cancel();
  });
});
