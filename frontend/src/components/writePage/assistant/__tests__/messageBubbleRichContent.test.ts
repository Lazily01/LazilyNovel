import { describe, expect, it } from 'vitest';

import { rehypeChapterRefs } from '../MessageBubble';

type Node = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: Node[];
};

const run = (tree: Node) => {
  rehypeChapterRefs()(tree);
  return tree;
};

describe('rehypeChapterRefs', () => {
  it('句中标记替换为内联 chip，句子不再被劈成两个段落', () => {
    const tree: Node = {
      type: 'root',
      children: [
        {
          type: 'element',
          tagName: 'p',
          children: [
            { type: 'text', value: '见【第1章】描述' },
          ],
        },
      ],
    };
    run(tree);
    const p = tree.children![0];
    expect(p.children).toHaveLength(3);
    expect(p.children![0]).toMatchObject({ type: 'text', value: '见' });
    const chip = p.children![1];
    expect(chip).toMatchObject({ type: 'element', tagName: 'span' });
    expect((chip.children![0].value)).toBe('第1章');
    expect(chip.properties!.title).toContain('引用溯源');
    expect(p.children![2]).toMatchObject({ type: 'text', value: '描述' });
  });

  it('无标记的文本原样保留', () => {
    const tree: Node = {
      type: 'root',
      children: [{ type: 'text', value: '普通文本' }],
    };
    run(tree);
    expect(tree.children![0]).toMatchObject({ type: 'text', value: '普通文本' });
  });

  it('代码块与行内代码内跳过替换', () => {
    const tree: Node = {
      type: 'root',
      children: [
        {
          type: 'element',
          tagName: 'pre',
          children: [
            { type: 'element', tagName: 'code', children: [{ type: 'text', value: '【第1章】' }] },
          ],
        },
        {
          type: 'element',
          tagName: 'p',
          children: [
            { type: 'element', tagName: 'code', children: [{ type: 'text', value: '见【第2章】' }] },
          ],
        },
      ],
    };
    run(tree);
    const pre = tree.children![0];
    expect(pre.children![0].children![0]).toMatchObject({ type: 'text', value: '【第1章】' });
    const inline = tree.children![1].children![0];
    expect(inline.children![0]).toMatchObject({ type: 'text', value: '见【第2章】' });
  });

  it('递归进嵌套结构（列表项内的标记照常替换）', () => {
    const tree: Node = {
      type: 'root',
      children: [
        {
          type: 'element',
          tagName: 'ul',
          children: [
            {
              type: 'element',
              tagName: 'li',
              children: [{ type: 'text', value: '要点【第3章】结束' }],
            },
          ],
        },
      ],
    };
    run(tree);
    const li = tree.children![0].children![0];
    expect(li.children).toHaveLength(3);
    expect(li.children![1]).toMatchObject({ type: 'element', tagName: 'span' });
  });
});
