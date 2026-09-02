import { describe, expect, it } from 'vitest';

import {
  QUOTE_PREVIEW_MAX,
  shortTitle,
  stripMarkdownHeadings,
  textToHtml,
  toolLabel,
} from '../utils';

describe('textToHtml', () => {
  it('按空行分段、段内换行合并、转义特殊字符', () => {
    expect(textToHtml('第一句\n第二句\n\n第二段')).toBe('<p>第一句第二句</p><p>第二段</p>');
    expect(textToHtml('a & b < c')).toBe('<p>a &amp; b &lt; c</p>');
  });

  it('空输入返回空段落', () => {
    expect(textToHtml('')).toBe('<p></p>');
    expect(textToHtml('\n\n')).toBe('<p></p>');
  });
});

describe('stripMarkdownHeadings', () => {
  it('去掉 1-6 级标题行，保留正文与空行', () => {
    expect(stripMarkdownHeadings('# 标题\n正文')).toBe('正文');
    expect(stripMarkdownHeadings('###### 六级\n## 二级\n正常段落')).toBe('正常段落');
    expect(stripMarkdownHeadings('没有标题的正文')).toBe('没有标题的正文');
  });
});

describe('toolLabel', () => {
  it('已知工具名映射中文标签', () => {
    expect(toolLabel('write_chapter')).toBe('撰写章节正文');
    expect(toolLabel('check_appeal')).toBe('商业验收');
  });

  it('未知工具名回退通用标签', () => {
    expect(toolLabel('unknown_tool')).toBe('调用工具');
  });
});

describe('shortTitle', () => {
  it('空标题回退「新对话」，超长截断加省略号', () => {
    expect(shortTitle('')).toBe('新对话');
    expect(shortTitle('   ')).toBe('新对话');
    expect(shortTitle('一二三四五六七')).toBe('一二三四五六…');
    expect(shortTitle('短标题')).toBe('短标题');
  });

  it('支持自定义 max', () => {
    expect(shortTitle('一二三四五', 3)).toBe('一二三…');
  });
});

describe('QUOTE_PREVIEW_MAX', () => {
  it('引用预览上限为 80', () => {
    expect(QUOTE_PREVIEW_MAX).toBe(80);
  });
});
