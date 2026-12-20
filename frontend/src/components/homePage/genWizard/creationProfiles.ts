export type CreationProfileId = 'short' | 'medium' | 'long' | 'script';

export interface CreationProfile {
  id: CreationProfileId;
  label: string;
  unit: '章' | '集';
  form: 'novel' | 'script';
  totalWords?: [number, number];
  chapters?: [number, number];
  episodes?: [number, number];
  defaultChapters: number;
  defaultWords: number;
  defaultEpisodes: number;
  defaultMinutes: number;
  wordPresets: number[];
  budgets: {
    coreCharacters: number;
    foreshadowingPlan: number;
    activeForeshadowing: number;
  };
  planTitle: string;
  progressTitle: string;
  resultTitle: string;
  cta: string;
  structureLabel: string;
  showChapterTarget: boolean;
  showTotalWordsHint: boolean;
}

const PROFILES: Record<CreationProfileId, CreationProfile> = {
  short: {
    id: 'short',
    label: '短篇',
    unit: '章',
    form: 'novel',
    totalWords: [10_000, 30_000],
    chapters: [5, 10],
    defaultChapters: 8,
    defaultWords: 2_000,
    defaultEpisodes: 0,
    defaultMinutes: 0,
    wordPresets: [1_500, 2_000, 3_000],
    budgets: { coreCharacters: 4, foreshadowingPlan: 8, activeForeshadowing: 4 },
    planTitle: '正在生成短篇方案',
    progressTitle: '正在生成短篇方案',
    resultTitle: '短篇方案',
    cta: '生成短篇方案（概要+人物+章节）',
    structureLabel: '按短篇规则：单线推进，5-10 章内收束',
    showChapterTarget: false,
    showTotalWordsHint: true,
  },
  medium: {
    id: 'medium',
    label: '中篇',
    unit: '章',
    form: 'novel',
    totalWords: [100_000, 300_000],
    chapters: [40, 100],
    defaultChapters: 60,
    defaultWords: 2_000,
    defaultEpisodes: 0,
    defaultMinutes: 0,
    wordPresets: [1_500, 2_000, 3_000],
    budgets: { coreCharacters: 10, foreshadowingPlan: 15, activeForeshadowing: 8 },
    planTitle: '正在生成中篇规划',
    progressTitle: '正在生成中篇规划',
    resultTitle: '中篇规划',
    cta: '生成中篇规划（主线+阶段+章节）',
    structureLabel: '按中篇规则：主线+支线，40-100 章完整收束',
    showChapterTarget: true,
    showTotalWordsHint: true,
  },
  long: {
    id: 'long',
    label: '长篇',
    unit: '章',
    form: 'novel',
    totalWords: [800_000, 2_000_000],
    chapters: [300, 1_000],
    defaultChapters: 1_000,
    defaultWords: 2_000,
    defaultEpisodes: 0,
    defaultMinutes: 0,
    wordPresets: [1_500, 2_000, 3_000],
    budgets: { coreCharacters: 18, foreshadowingPlan: 24, activeForeshadowing: 12 },
    planTitle: '正在生成全书规划',
    progressTitle: '正在生成全书规划',
    resultTitle: '全书规划',
    cta: '生成全书规划（概要+圣经+前10章）',
    structureLabel: '按长篇规则：多卷连载，首批 10-12 章',
    showChapterTarget: true,
    showTotalWordsHint: true,
  },
  script: {
    id: 'script',
    label: '短剧',
    unit: '集',
    form: 'script',
    episodes: [30, 100],
    defaultChapters: 0,
    defaultWords: 0,
    defaultEpisodes: 60,
    defaultMinutes: 3,
    wordPresets: [],
    budgets: { coreCharacters: 8, foreshadowingPlan: 10, activeForeshadowing: 6 },
    planTitle: '正在生成短剧骨架',
    progressTitle: '正在生成短剧骨架',
    resultTitle: '短剧骨架',
    cta: '生成短剧骨架（五件套）',
    structureLabel: '按短剧规则：分集冲突、卡点与剧本格式',
    showChapterTarget: false,
    showTotalWordsHint: false,
  },
};

export function getCreationProfile(length: string): CreationProfile {
  const text = (length || '').trim();
  const low = text.toLowerCase();
  if (text.includes('短剧') || text.includes('剧本') || low === 'script') return PROFILES.script;
  if (text.includes('中篇') || text.includes('10~30') || text.includes('10-30')) return PROFILES.medium;
  if (text.includes('短篇') || text.includes('3万') || low === 'short') return PROFILES.short;
  return PROFILES.long;
}
