import { describe, expect, it } from 'vitest';

import { extractJsonLoose } from '../jsonRepair';

describe('extractJsonLoose', () => {
  it('parses clean JSON directly', () => {
    expect(extractJsonLoose('{"a": 1}')).toEqual({ a: 1 });
    expect(extractJsonLoose('[{"v": "第一卷"}]')).toEqual([{ v: '第一卷' }]);
  });

  it('strips code fences', () => {
    expect(extractJsonLoose('```json\n{"title": "夜间循环"}\n```')).toEqual({
      title: '夜间循环',
    });
  });

  it('extracts JSON embedded in prose', () => {
    const raw = '好的，以下是策划案：\n{"premise": "便利店夜班"}\n希望有帮助。';
    expect(extractJsonLoose(raw)).toEqual({ premise: '便利店夜班' });
  });

  it('repairs invalid escapes inside string values (real-world deepseek sample)', () => {
    const raw = '{"name": "老人", "contempt": \\"你只有五十五分钟。\\""}';
    const out = extractJsonLoose(raw) as { name: string; contempt: string };
    expect(out.name).toBe('老人');
    expect(out.contempt).toContain('你只有五十五分钟');
  });

  it('removes trailing commas', () => {
    expect(extractJsonLoose('{"a": [1, 2,],}')).toEqual({ a: [1, 2] });
  });

  it('completes truncated output structurally', () => {
    expect(extractJsonLoose('{"items": [{"name": "x"}, {"na')).toEqual({
      items: [{ name: 'x' }, { na: null }],
    });
    expect(extractJsonLoose('{"title": "夜间')).toEqual({ title: '夜间' });
  });

  it('throws on empty and non-JSON text', () => {
    expect(() => extractJsonLoose('   ')).toThrow();
    expect(() => extractJsonLoose('这不是 JSON，一点也不像。')).toThrow();
  });
});
