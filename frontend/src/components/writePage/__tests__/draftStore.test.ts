import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearDraft, draftKey, readDraft, writeDraft } from '../draftStore';

const DAY = 24 * 60 * 60 * 1000;

describe('draftStore', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it('写入后可读回，清除后消失', () => {
    writeDraft(7, '<p>草稿</p>');
    expect(readDraft(7)?.html).toBe('<p>草稿</p>');
    clearDraft(7);
    expect(readDraft(7)).toBeNull();
  });

  it('不同章节互不干扰', () => {
    writeDraft(1, '<p>a</p>');
    writeDraft(2, '<p>b</p>');
    expect(readDraft(1)?.html).toBe('<p>a</p>');
    expect(readDraft(2)?.html).toBe('<p>b</p>');
  });

  it('超过 7 天的草稿读到即删', () => {
    localStorage.setItem(draftKey(3), JSON.stringify({ html: '<p>旧</p>', at: Date.now() - 8 * DAY }));
    expect(readDraft(3)).toBeNull();
    expect(localStorage.getItem(draftKey(3))).toBeNull();
  });

  it('损坏的 JSON 不影响读取', () => {
    localStorage.setItem(draftKey(4), '{不是 json');
    expect(readDraft(4)).toBeNull();
  });

  it('结构不完整的条目视为无效', () => {
    localStorage.setItem(draftKey(5), JSON.stringify({ html: '<p>x</p>' }));
    expect(readDraft(5)).toBeNull();
  });

  it('超大内容不写兜底（避免写爆配额）', () => {
    writeDraft(6, 'x'.repeat(400_001));
    expect(localStorage.getItem(draftKey(6))).toBeNull();
  });

  it('空内容不写', () => {
    writeDraft(8, '');
    expect(localStorage.getItem(draftKey(8))).toBeNull();
  });

  it('条目数压到上限内，保留最新的', () => {
    // 用"当前时间往后递增"的假时钟：既让最新可判定，又不触发 7 天时效清理
    const base = Date.now();
    const clock = vi.spyOn(Date, 'now');
    for (let i = 1; i <= 25; i += 1) {
      clock.mockReturnValue(base + i * 1000);
      writeDraft(i, `<p>${i}</p>`);
    }

    const keys = Object.keys(localStorage).filter((k) => k.startsWith('novel:draft:'));
    expect(keys.length).toBeLessThanOrEqual(20);
    // 最后写的 25 一定还在
    expect(readDraft(25)?.html).toBe('<p>25</p>');
    // 最早写的 1 已被挤掉
    expect(localStorage.getItem(draftKey(1))).toBeNull();
  });

  it('localStorage 抛错时静默降级（无痕模式）', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError');
    });
    expect(() => writeDraft(9, '<p>x</p>')).not.toThrow();
    spy.mockRestore();
  });
});
