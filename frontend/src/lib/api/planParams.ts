/** 拍板规划参数：推荐制（系统推荐 + 理由 + 可微调）。
 *
 * 方案B「参数前置 · 一步闭环」：用户不该在不了解后果的情况下做选择题，
 * 所有参数均为系统推荐值（点开可看推荐理由），拍板前可微调。
 * 详见 docs/拍板一步闭环-实施方案.md §2.4/2.5。
 */
import type { BookDetail, Candidate } from './market';
import type { WritingPack } from './writingPacks';

// ─── 类型 ──────────────────────────────────────────────

export interface ChapterPlan {
  chapters: number;
  wordsPerChapter: number;
  /** 推荐理由（展示给用户：对标体量 + 题材中位 + 平台惯例 → 推荐值） */
  reason: string;
}

export type PlanType = '短篇' | '长篇' | '短剧';

export type ManualField = 'type' | 'chapterPlan' | 'platform' | 'genre' | 'audience' | 'style' | 'viewpoint';

export interface PlanParams {
  type: PlanType;
  chapterPlan: ChapterPlan;
  platform: string;
  genre: string;
  audience: string;
  /** 文风包名（人类可读，进 gen-outline 提示词）。空 = 不指定。 */
  style: string;
  /** 文风包 id（进 apply-outline，落 story.style_constraint）。与 style 成对出现。 */
  stylePackId: string;
  /** 叙事视角：第一人称 / 第三人称。进 gen-outline，并落 story.perspective。 */
  viewpoint: string;
  /** 所有字段均为自动识别/默认推荐，用户未改过任何一项 */
  autoDetected: boolean;
  /** 用户手动改过的字段：切候选时保留，其余跟随重算 */
  manualFields: ManualField[];
}

/** 对标书体量（推荐引擎三源之一） */
export interface BenchmarkVolume {
  words?: number;
  chapters?: number;
}

// ─── 基准常量表（按运营需要扩充） ────────────────────────

/** 平台每章字数基准 [下限, 上限] */
export const PLATFORM_WORD_BASE: Record<string, [number, number]> = {
  番茄: [2000, 2400],
  起点: [2500, 3000],
  七猫: [2000, 2400],
  掌阅: [2000, 2600],
};

/** 题材完本字数中位（万字）[下限, 上限] */
export const GENRE_MEDIAN_WORDS: Record<string, [number, number]> = {
  都市: [90, 130],
  玄幻: [120, 200],
  仙侠: [100, 160],
  言情: [60, 100],
  悬疑: [60, 100],
  科幻: [80, 140],
  历史: [100, 160],
  游戏: [80, 120],
};

/** 作品类型的兜底完本中位（万字，题材表未命中时用） */
export const TYPE_MEDIAN_WORDS: Record<PlanType, [number, number]> = {
  短篇: [4, 6],
  长篇: [80, 120],
  短剧: [7, 9],
};

/** 短剧每集剧本字数基准 */
const SHORT_DRAMA_WORDS = 900;

export const PLATFORMS = ['番茄', '起点', '七猫', '掌阅', '纯文学'];
export const AUDIENCES = ['男频', '女频', '全频'];
export const GENRES = ['玄幻', '都市', '言情', '悬疑', '科幻', '仙侠', '历史', '游戏'];

// ─── 推荐引擎 ──────────────────────────────────────────

/** 从扫榜对标书粗算体量：章数 = 章节数组长度，字数 = 正文长度累加 */
export function benchmarkVolumeOf(book?: BookDetail | null): BenchmarkVolume | undefined {
  if (!book?.chapters?.length) return undefined;
  return {
    chapters: book.chapters.length,
    words: book.chapters.reduce((s, c) => s + (c.text?.length ?? 0), 0),
  };
}

/** 章节规划推荐：对标体量 + 题材完本中位 + 平台每章惯例 → { chapters, wordsPerChapter, reason } */
export function recommendChapterPlan(
  benchmark: BenchmarkVolume | undefined,
  platform: string,
  genre: string,
  type: PlanType = '长篇',
): ChapterPlan {
  if (type === '短剧') {
    const [mLo, mHi] = TYPE_MEDIAN_WORDS.短剧;
    const episodes = Math.round((mLo + mHi) * 10000 / SHORT_DRAMA_WORDS / 10) * 10;
    return {
      chapters: episodes,
      wordsPerChapter: SHORT_DRAMA_WORDS,
      reason: `推荐依据：短剧主流完本体量 ${mLo}–${mHi} 万字、每集剧本约 ${SHORT_DRAMA_WORDS} 字 → 推荐 ${episodes} 集`,
    };
  }
  const [lo, hi] = PLATFORM_WORD_BASE[platform] ?? [2000, 2400];
  const wordsPerChapter = Math.round((lo + hi) / 2 / 100) * 100;
  const genreMed = GENRE_MEDIAN_WORDS[genre];
  const typeMed = TYPE_MEDIAN_WORDS[type];
  const [mLo, mHi] = genreMed ?? (type === '短篇' ? typeMed : TYPE_MEDIAN_WORDS.长篇);
  const targetWords = Math.round((mLo + mHi) / 2) * 10000;
  const chapters = Math.max(20, Math.round(targetWords / wordsPerChapter));
  const bench =
    benchmark?.chapters
      ? `对标体量约 ${Math.round((benchmark.words ?? 0) / 10000)} 万字 / ${benchmark.chapters} 章；`
      : '';
  const scope = genreMed ? `${genre}完本中位 ${mLo}–${mHi} 万字` : `${type}常见体量 ${mLo}–${mHi} 万字`;
  return {
    chapters,
    wordsPerChapter,
    reason:
      `推荐依据：` +
      bench +
      `${scope}；${platform}惯例 ${lo}–${hi} 字/章 → ` +
      `推荐 ${chapters} 章 × ${wordsPerChapter} 字 ≈ ${((chapters * wordsPerChapter) / 10000).toFixed(0)} 万字`,
  };
}

// ─── 初始化 / 切候选重算 ────────────────────────────────

/** 拍板页初始化：候选提供 genre，platform/audience 暂无结构化来源走默认（诚实标记非自动识别） */
export function initPlanParams(
  candidate: Candidate | undefined,
  benchmark: BenchmarkVolume | undefined,
): PlanParams {
  const genre = candidate?.genre || '都市';
  const platform = '番茄';
  return {
    type: '长篇',
    chapterPlan: recommendChapterPlan(benchmark, platform, genre, '长篇'),
    platform,
    genre,
    audience: '全频',
    style: '',
    stylePackId: '',
    viewpoint: '第三人称',
    autoDetected: false,
    manualFields: [],
  };
}

/** 文风推荐：按 平台(+3) > 读者(+2) > 题材(+2/+1) 在写作包 tags 里打分。
 *
 * 扫榜建书和一句话建书共用同一批 app/data/writing_packs/styles；
 * 这里只做「按参数挑一个最贴近的」，挑不到就返回 null（= 不指定，不硬塞）。
 */
export function recommendStylePack(
  packs: WritingPack[],
  platform: string,
  genre: string,
  audience: string,
): WritingPack | null {
  const norm = (s: string) => (s || '').trim().toLowerCase();
  const p = norm(platform);
  const a = norm(audience);
  const g = norm(genre);
  let best: { pack: WritingPack; score: number } | null = null;
  for (const pack of packs) {
    const tags = (pack.tags ?? []).map(norm);
    let score = 0;
    if (p && tags.includes(p)) score += 3;
    if (a && tags.includes(a)) score += 2;
    if (g && tags.includes(g)) score += 2;
    else if (g && tags.some((t) => t.includes(g) || g.includes(t))) score += 1;
    if (score > 0 && (!best || score > best.score)) best = { pack, score };
  }
  return best?.pack ?? null;
}

/** 切候选：手动改过的字段保留，其余跟随新候选重算（per-field 规则） */
export function rerollOnCandidateChange(
  prev: PlanParams,
  candidate: Candidate | undefined,
  benchmark: BenchmarkVolume | undefined,
): PlanParams {
  const manual = new Set<ManualField>(prev.manualFields);
  const next: PlanParams = { ...prev, manualFields: [...prev.manualFields] };
  if (!manual.has('genre')) next.genre = candidate?.genre || prev.genre;
  if (!manual.has('chapterPlan')) {
    next.chapterPlan = recommendChapterPlan(benchmark, next.platform, next.genre, next.type);
  }
  next.autoDetected = next.manualFields.length === 0;
  return next;
}

/** 标记某字段被手动修改（返回新对象，不可变更新） */
export function withManual<K extends ManualField>(
  params: PlanParams,
  field: K,
  value: PlanParams[K],
): PlanParams {
  const manualFields = params.manualFields.includes(field)
    ? params.manualFields
    : [...params.manualFields, field];
  return { ...params, [field]: value, manualFields, autoDetected: false };
}

// ─── 换算展示 ──────────────────────────────────────────

/** 章节规划 Popover 的实时换算条：总字数 / 完本天数 / 每卷章数 */
export function chapterPlanSummary(plan: ChapterPlan, type: PlanType): string {
  if (type === '短剧') {
    return `共 ${plan.chapters} 集 · 剧本约 ${((plan.chapters * plan.wordsPerChapter) / 10000).toFixed(1)} 万字`;
  }
  const totalWan = (plan.chapters * plan.wordsPerChapter) / 10000;
  const perDay = type === '短篇' ? 1 : 2;
  const days = Math.ceil(plan.chapters / perDay);
  const perVol = Math.round(plan.chapters / 3);
  return `约 ${totalWan.toFixed(1)} 万字 · 日更 ${perDay} 章约需 ${days} 天完本 · 大纲 3 卷均分约 ${perVol} 章/卷`;
}
