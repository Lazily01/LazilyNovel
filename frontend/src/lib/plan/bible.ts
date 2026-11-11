/**
 * bible（作品圣经）的资产固化 —— 建书路径的共享逻辑。
 *
 * ## 为什么抽出来
 *
 * 「每章字数 / 平台 / 金手指 / 参考作品」这四项必须在建书时写进 `bible`，
 * 因为**写作引擎是靠读 bible 来工作的**：
 * - `word_count` → 每章目标字数（±200 验收）
 * - `platform`   → 商业/文学模式规则
 * - `golden_finger` / `reference_work` → 写章资产
 *
 * 此前这段逻辑在两处**各写了一份**，且已经出现语义漂移风险：
 * - `components/homePage/GenWizardModal.tsx`（一句话建书）
 * - `components/market/MarketFlow.tsx`（扫榜建书）
 *
 * 两份实现一旦漂移，就会出现"同样一句话建的书，写作行为和扫榜建的
 * 不一样"——而且这种差异**不会报错**，只会表现成"这本书写歪了"。
 * 收敛成单一实现，就不存在漂移的可能。
 */
import type { WizardOutline } from '../../components/homePage/genWizard/types';

/** 建书时可由用户/上游提供的四项写作资产。 */
export interface BibleAssets {
  /** 每章目标字数。`<= 0` 或空 → 不写入（沿用 LLM 原本给的或默认值） */
  wordsPerChapter?: number | null;
  /** 全书目标章数；首批生成的大纲可以只覆盖前几卷。 */
  totalChapters?: number | null;
  /** 平台/赛道：番茄 / 七猫 / 起点 / 掌阅 / 纯文学 */
  platform?: string | null;
  /** 金手指（主角核心优势） */
  goldenFinger?: string | null;
  /** 参考作品（对标书） */
  referenceWork?: string | null;
}

/**
 * 把建书参数固化进 outline.bible，返回**新对象**（不改原对象）。
 *
 * 写入规则统一为「**有值才覆盖**」：
 * - 空字符串 / null / `<=0` 的字数一律不写，避免用空值盖掉 LLM 已生成的内容。
 * - 字符串统一 `trim()` 后判空 —— 前后空格不应被视为"有值"。
 */
export function finalizeBible(outline: WizardOutline, assets: BibleAssets): WizardOutline {
  const bible = { ...(outline.bible ?? {}) } as Record<string, unknown>;

  const words = assets.wordsPerChapter;
  if (typeof words === 'number' && Number.isFinite(words) && words > 0) {
    bible.word_count = words;
  }
  const total = assets.totalChapters;
  if (typeof total === 'number' && Number.isInteger(total) && total > 0) {
    bible.total_chapters = total;
  }
  if (assets.platform) {
    bible.platform = assets.platform;
  }
  const goldenFinger = assets.goldenFinger?.trim();
  if (goldenFinger) {
    bible.golden_finger = goldenFinger;
  }
  const referenceWork = assets.referenceWork?.trim();
  if (referenceWork) {
    bible.reference_work = referenceWork;
  }

  return { ...outline, bible };
}

/**
 * 把建书访谈的四项素材合并进规划 bible。
 *
 * 访谈是硬约束：规划模型即使漏写，也不能让主角/动机/冲突/开场在建书时消失。
 * 保留模型已经生成的 personality/arc 等丰富字段，只覆盖访谈明确给出的四项。
 */
export function mergeInterviewBible(
  outline: WizardOutline,
  interview?: Record<string, string>,
): WizardOutline {
  const source = Object.fromEntries(
    Object.entries(interview ?? {}).filter(([, value]) => (value || '').trim()),
  );
  if (!Object.keys(source).length) return outline;

  const bible = { ...(outline.bible ?? {}) } as Record<string, unknown>;
  const protagonist = { ...((bible.protagonist as Record<string, unknown> | undefined) ?? {}) };
  if (source.protagonist) {
    protagonist.name = source.protagonist_name || protagonist.name || source.protagonist.slice(0, 20);
    protagonist.identity = source.protagonist;
  }
  if (source.motivation) protagonist.motivation = source.motivation;
  if (source.cost) protagonist.cost = source.cost;
  if (source.pronoun) protagonist.pronoun = source.pronoun;
  if (Object.keys(protagonist).length) bible.protagonist = protagonist;
  if (source.core_conflict) bible.core_conflict = source.core_conflict;
  if (source.opening_hook) {
    const mainline = { ...((bible.mainline as Record<string, unknown> | undefined) ?? {}) };
    mainline.opening = source.opening_hook;
    bible.mainline = mainline;
  }
  bible.interview = source;
  return { ...outline, bible: bible as WizardOutline['bible'] };
}
