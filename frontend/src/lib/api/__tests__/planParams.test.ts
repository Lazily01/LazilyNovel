/** 扫榜拍板页的规划参数：文风推荐与默认值。
 *
 * 背景：一句话建书会把用户选的文风包 id 落成 story.style_constraint，
 * 写章链路按它执行；扫榜建书此前 style 恒为 ''、也不传 style_pack_id，
 * 等于「选没选文风一个样」。这里把推荐规则钉住。
 */
import { describe, expect, it } from 'vitest';
import { initPlanParams, recommendStylePack } from '../planParams';
import type { WritingPack } from '../writingPacks';

const pack = (id: string, name: string, tags: string[]): WritingPack => ({
  id, name, kind: 'styles', tags,
});

const PACKS: WritingPack[] = [
  pack('guyan-elegant', '女频古言·典雅', ['女频', '古言', '细腻', '言情']),
  pack('tomato-fast', '番茄快节奏', ['番茄', '男频', '快节奏', '爽文']),
  pack('qidian-serial', '起点长线', ['起点', '男频', '长篇']),
];

describe('recommendStylePack', () => {
  it('平台命中优先于其它维度', () => {
    const hit = recommendStylePack(PACKS, '番茄', '玄幻', '男频');
    expect(hit?.id).toBe('tomato-fast');
  });

  it('平台不命中时按读者+题材挑', () => {
    const hit = recommendStylePack(PACKS, '七猫', '古言', '女频');
    expect(hit?.id).toBe('guyan-elegant');
  });

  it('全都不命中返回 null（= 不指定，不硬塞）', () => {
    expect(recommendStylePack(PACKS, '纯文学', '悬疑', '全频')).toBeNull();
  });

  it('空包列表返回 null', () => {
    expect(recommendStylePack([], '番茄', '都市', '男频')).toBeNull();
  });
});

describe('initPlanParams', () => {
  it('文风默认留空，由推荐逻辑回填', () => {
    const params = initPlanParams({ genre: '都市' } as never, undefined);
    expect(params.style).toBe('');
    expect(params.stylePackId).toBe('');
    expect(params.manualFields).toEqual([]);
  });
});
