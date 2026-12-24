/**
 * AI 写作向导弹窗（步骤切换 + 大结果页）：
 * - 表单步骤：单弹窗，只说需求（表单）；编号已解耦（方案B 3.3）
 * - 点击生成 → 生成中视图（实时进度）
 * - 生成完 → 结果页（大弹窗）：② 概要+故事圣经+大纲（左右分栏）→ ③ DNA+节拍表（左右分栏）
 */
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Info,
  Loader2,
  RefreshCw,
  SlidersHorizontal,
} from 'lucide-react';
import { Popover } from 'radix-ui';
import { toast } from 'sonner';
import { createScript, getScriptOutline, streamScriptOutline } from '../../lib/api/scriptWriting';
import { listWritingPacks, type WritingPack } from '../../lib/api/writingPacks';
import { getGenerationJob } from '../../lib/api/generationJobs';
import { recommendStylePack } from '../../lib/api/planParams';
import { LS_KEYS } from '../../lib/persist';
import '../home/v2/home-v2.css';
import AppModal from '../shared/AppModal';
import ModalStepTransition from '../shared/ModalStepTransition';
import './genWizard/gen-wizard.css';
import {
  PLATFORMS,
  SCRIPT_DURATIONS,
  SCRIPT_EPISODE_COUNTS,
  SCRIPT_PLATFORMS,
  STYLES,
  VIEWPOINTS,
  WORD_COUNTS,
} from './genWizard/constants';
import { getCreationProfile } from './genWizard/creationProfiles';
import { ProgressBlock, PlanProgress } from './genWizard/ProgressBlock';
import PlanResultView from './genWizard/PlanResultView';
import StyleMatchPicker from './genWizard/StyleMatchPicker';
import type { WizardBible, WizardOutline } from './genWizard/types';
import {
  getWizardPlanRun,
  hydrateWizardPlanRun,
  patchWizardOutline,
  resetWizardPlanRun,
  startWizardMaterials,
  startWizardPlanRun,
  subscribeWizardPlanRun,
} from './genWizard/wizardPlanRun';
import { finalizeBible, mergeInterviewBible } from '../../lib/plan/bible';

export type { WizardBible, WizardOutline };

/** 短剧五件套预览结构（后端 /api/scripts 的 outline JSON） */
export interface WizardScriptOutline {
  source?: string;
  params?: Record<string, unknown>;
  adaptation?: { core?: string };
  characters?: { id?: string; name?: string; role?: string; tier?: string; arc?: string }[];
  scenes?: { id?: string; name?: string; primary?: boolean }[];
  beats?: { id?: string; type?: string; weight?: string; episode?: number; setup?: string; payoff?: string }[];
  episodes?: { ep?: number; synopsis?: string; hook?: string; suspense?: string; sceneIds?: string[]; characterIds?: string[] }[];
}

// key 统一由 lib/persist 的 LS_KEYS 提供（值与历史版本一致，老用户草稿不丢）
const DRAFT_KEY = LS_KEYS.genWizardDraft;
const AUTO_WRITE_COUNTS = [0, 1, 2, 3, 4, 5] as const;

/** 扫榜候选等外部入口的预填值（都可选，向导表单仍可改） */
export interface WizardInitialExtras {
  bookTitle?: string;
  protagonist?: string;
  goldenFinger?: string;
  platform?: string;
  style?: string;
  viewpoint?: string;
  wordCount?: number;
  totalChapters?: number;
  /** 建书访谈四项：作为规划硬约束，并合并进 bible。 */
  interview?: Record<string, string>;
  openingHook?: string;
  /** 来自建书访谈：锁定建书时已选的形态/视角，不允许在规划阶段改。 */
  fromInterview?: boolean;
  /** 建书后自动连续写作的章节数（访谈入口默认只写第 1 章）。 */
  autoWriteCount?: number;
}

interface Props {
  open: boolean;
  initialPrompt?: string;
  genre: string;
  audience: string;
  length: string;
  /** 扫榜预填：书名/主角/金手指等（高级选项字段自动回填） */
  initialExtras?: WizardInitialExtras;
  /** 市场拆解参考（爽感骨架 + 避坑结论）：生成全书规划时注入上下文 */
  marketContext?: string;
  /** 同一次市场建书任务从后台返回时，允许恢复它自己的草稿。 */
  resumeDraft?: boolean;
  /** 由建书访谈等已填完设定的入口跳入时，挂载后直接开跑规划推演 */
  autoStart?: boolean;
  onClose: () => void;
  /** 关闭后从 toast「回到进度」重新打开弹窗（App 负责用上次配置再挂一次） */
  onReopen?: () => void;
  /** 小说：outline+materials；短剧：scriptOutline+scriptStoryId（第三个/第四个参数） */
  onConfirm: (
    outline: WizardOutline,
    materials: { dna: string; beats: string } | null,
    scriptOutline?: WizardScriptOutline,
    scriptStoryId?: number,
    /**
     * 表单里的建书参数（题材/读者/篇幅）。
     *
     * 2026-09-22 实测 bug：此前只传 outline+materials，App 只好去读打开弹窗时的
     * genWizard 快照（里面只有一句话 prompt）→ genre/audience 恒为空，后端落
     * 「其他 / 全频」。作者在向导里选完 悬疑 + 男频，书建成后却变成「全频·其他」，
     * 而读者/题材是写作规则要用的（女频书被当全频写）。改为确认时显式带出。
     */
    meta?: {
       genre?: string;
       audience?: string;
       length?: string;
       prompt?: string;
       /** 文风包 id（/api/writing-packs 的 styles[].id）。 */
       style_pack_id?: string;
       /** 平台包 id（/api/writing-packs 的 platforms[].id）。 */
       platform_pack_id?: string;
       platform?: string;
       word_count?: number;
       total_chapters?: number;
       /** 叙事视角（第一人称/第三人称）：建书即落 story.perspective，章契约据此查 POV。 */
       perspective?: string;
       /** 建书后自动连续写作的章节数（1–5，默认前 3 章）。 */
       auto_write_chapters?: number;
       /** 作者贴样章提取的自定义文风配方（随建书一并落入 story.style_constraint）。 */
       custom_style_constraint?: Record<string, unknown>;
     },
  ) => void | Promise<void>;
}

export function GenWizardModal({
  open,
  initialPrompt = '',
  genre: initialGenre,
  audience: initialAudience,
  length: initialLength,
  initialExtras,
  marketContext,
  resumeDraft = false,
  autoStart = false,
  onClose,
  onReopen,
  onConfirm,
}: Props) {
  // ── 步骤1：需求表单 ──
  const initialCreationProfile = getCreationProfile(initialLength || '长篇');
  const [prompt, setPrompt] = useState(initialPrompt);
  const [genre, setGenre] = useState(initialGenre || '其他');
  const [audience, setAudience] = useState(initialAudience || '全频');
  const [length, setLength] = useState(initialLength || '长篇');
  const [protagonist, setProtagonist] = useState(initialExtras?.protagonist ?? '');
  const [bookTitle, setBookTitle] = useState(initialExtras?.bookTitle ?? '');
  const [style, setStyle] = useState(initialExtras?.style ?? '');
  // 文风包 id：与 style（人类可读名）并存。名字进 gen-outline 的提示词，
  // id 进 apply-outline —— 建书时后端才能把「逐条指令+可核对参数」快照进
  // story.style_constraint，写章链路才读得到（此前只存一行 tone，等于没选）。
  const [stylePackId, setStylePackId] = useState('');
  const [stylePacks, setStylePacks] = useState<WritingPack[]>([]);
  const [platformPacks, setPlatformPacks] = useState<WritingPack[]>([]);
  const [styleMoreOpen, setStyleMoreOpen] = useState(false);
  const styleRecommendedRef = useRef(false);
  const [viewpoint, setViewpoint] = useState(initialExtras?.viewpoint ?? '第三人称');
  const [wordCount, setWordCount] = useState(
    initialExtras?.wordCount ?? initialCreationProfile.defaultWords,
  );
  const [platform, setPlatform] = useState(initialExtras?.platform ?? '番茄');
  const [goldenFinger, setGoldenFinger] = useState(initialExtras?.goldenFinger ?? '');
  const [referenceWork, setReferenceWork] = useState('');
  const [openingHook, setOpeningHook] = useState(initialExtras?.openingHook ?? '');
  const [customStyleConstraint, setCustomStyleConstraint] = useState<Record<string, unknown> | null>(null);
  // 样章文风与预设包互斥：提取出样章后清掉旧 stylePackId，避免把样章挂到无关包名下。
  const applyCustomStyle = useCallback((constraint: Record<string, unknown> | null) => {
    setCustomStyleConstraint(constraint);
    if (constraint) {
      setStyle(String(constraint.tone || '自定义文风'));
      setStylePackId('');
    } else {
      setStyle('');
      setStylePackId('');
    }
  }, []);
  const [totalChapters, setTotalChapters] = useState(
    initialExtras?.totalChapters ?? initialCreationProfile.defaultChapters,
  );
  // ── 草稿箱：X掉/刷新后可找回上次未确认的规划 ──
  const [draftInfo, setDraftInfo] = useState<{
    title: string;
    outline?: WizardOutline;
    scriptOutline?: WizardScriptOutline;
    scriptStoryId?: number | null;
  } | null>(null);

  const clearDraft = useCallback(() => {
    localStorage.removeItem(DRAFT_KEY);
    setDraftInfo(null);
    resetWizardPlanRun();
  }, []);

  // 文风包：后端 app/data/writing_packs 的权威清单（含逐条指令与可核对参数）。
  // 拉不到就退回 constants 的旧胶囊 —— 接口失败不该让向导空一块。
  useEffect(() => {
    if (!open) return;
    let alive = true;
    const form = length === '短篇' ? 'short' : getCreationProfile(length).form === 'script' ? 'script' : 'novel';
    void listWritingPacks(form)
      .then((groups) => {
        if (!alive) return;
        setStylePacks(groups.styles ?? []);
        setPlatformPacks(groups.platforms ?? []);
      })
      .catch(() => { if (alive) setStylePacks([]); });
    return () => { alive = false; };
  }, [open, length]);

  // 草稿/扫榜预填可能只有名字，或带着旧 id：包清单到了就以当前可见名字为准同步 id。
  useEffect(() => {
    if (!stylePacks.length) return;
    if (customStyleConstraint) {
      if (stylePackId) setStylePackId('');
      return;
    }
    if (!style) {
      if (stylePackId) setStylePackId('');
      return;
    }
    const hit = stylePacks.find(
      (p) => p.name === style || p.id === style || (p.aliases ?? []).includes(style),
    );
    if (hit && hit.id !== stylePackId) setStylePackId(hit.id);
  }, [style, stylePacks, stylePackId, customStyleConstraint]);

  // 文风不再是生成规划前的必选项：按题材/读者/平台推荐一个默认值，
  // 作为规划的节奏基线；正式开写前还可以在底部改成别的写章文风。
  useEffect(() => {
    if (styleRecommendedRef.current || !stylePacks.length) return;
    styleRecommendedRef.current = true;
    if (style) return;
    const recommended = recommendStylePack(stylePacks, platform, genre, audience);
    if (recommended) {
      setStyle(recommended.name);
      setStylePackId(recommended.id);
    }
  }, [stylePacks, style, platform, genre, audience]);

  const wizardRun = useSyncExternalStore(subscribeWizardPlanRun, getWizardPlanRun);
  const resolvedPlatformPackIdRef = useRef('');
  const [draftHydrated, setDraftHydrated] = useState(false);

  const restoreDraft = useCallback(() => {
    if (!draftInfo) return;
    if (draftInfo.scriptOutline) {
      setScriptOutline(draftInfo.scriptOutline);
      if (draftInfo.scriptStoryId) setScriptStoryId(draftInfo.scriptStoryId);
    } else if (draftInfo.outline) {
      hydrateWizardPlanRun(draftInfo.outline);
      startWizardMaterials({
        outline: draftInfo.outline,
        style,
        stylePackId,
        platform,
        platformPackId: resolvedPlatformPackIdRef.current,
      });
    }
    setDraftInfo(null);
  }, [draftInfo, style, stylePackId, platform]);

  // 打开时：优先接回活跃的模块级任务；若无则按需从 localStorage 恢复草稿
  useEffect(() => {
    if (!open) {
      setDraftHydrated(false);
      return;
    }
    try {
      let rawDraft: string | null = null;
      try {
        rawDraft = localStorage.getItem(DRAFT_KEY);
      } catch {
        rawDraft = null;
      }

      const hasExplicitSeed = Boolean(
        initialPrompt.trim() || marketContext || initialExtras || initialGenre.trim() || initialAudience.trim() || initialLength.trim(),
      );

      if (!resumeDraft) {
        const keepLiveRunning = wizardRun.phase === 'running' && !hasExplicitSeed;
        if (!keepLiveRunning) {
          resetWizardPlanRun();
          return;
        }
      }

      if (wizardRun.phase === 'running') {
        if (rawDraft) {
          try {
            const d = JSON.parse(rawDraft) as Record<string, unknown>;
            if (typeof d.prompt === 'string' && d.prompt) setPrompt(d.prompt);
          } catch { /* ignore */ }
        }
        return;
      }

      if (!rawDraft) {
        if (wizardRun.phase !== 'idle') {
          resetWizardPlanRun();
        }
        return;
      }

      try {
        const d = JSON.parse(rawDraft) as Record<string, unknown>;
        const str = (k: string) => typeof d[k] === 'string' ? (d[k] as string) : '';
        const num = (k: string) => typeof d[k] === 'number' ? (d[k] as number) : 0;
        if (str('prompt')) setPrompt(str('prompt'));
        if (str('genre')) setGenre(str('genre'));
        if (str('audience')) setAudience(str('audience'));
        if (str('length')) setLength(str('length'));
        if (str('platform')) setPlatform(str('platform'));
        if (str('style')) setStyle(str('style'));
        if (str('viewpoint')) setViewpoint(str('viewpoint'));
        if (str('stylePackId')) setStylePackId(str('stylePackId'));
        if (d.customStyleConstraint && typeof d.customStyleConstraint === 'object') {
          applyCustomStyle(d.customStyleConstraint as Record<string, unknown>);
        }
        if (num('wordCount')) setWordCount(num('wordCount'));
        if (str('protagonist')) setProtagonist(str('protagonist'));
        if (str('bookTitle')) setBookTitle(str('bookTitle'));
        if (str('goldenFinger')) setGoldenFinger(str('goldenFinger'));
        if (str('referenceWork')) setReferenceWork(str('referenceWork'));
        if (num('totalChapters')) setTotalChapters(num('totalChapters'));
        if (num('scriptDuration')) setScriptDuration(num('scriptDuration'));
        if (num('scriptEpisodes')) setScriptEpisodes(num('scriptEpisodes'));
        if (typeof d.scriptStoryId === 'number') setScriptStoryId(d.scriptStoryId);
        const so = d.outline || d.scriptOutline;
        if (so) {
          if (d.scriptOutline) {
            setScriptOutline(d.scriptOutline as WizardScriptOutline);
            if (typeof d.scriptStoryId === 'number') setScriptStoryId(d.scriptStoryId);
          } else {
            const restored = d.outline as WizardOutline;
            const matchesMemoryDone =
              wizardRun.phase === 'done'
              && wizardRun.outline?.title === restored.title
              && wizardRun.outline?.premise === restored.premise;
            if (!matchesMemoryDone) {
              hydrateWizardPlanRun(restored);
              startWizardMaterials({
                outline: restored,
                style: str('style') || style,
                stylePackId: str('stylePackId') || stylePackId,
                platform: str('platform') || platform,
                platformPackId: resolvedPlatformPackIdRef.current,
              });
            } else if (wizardRun.matsStatus === 'idle') {
              startWizardMaterials({
                outline: restored,
                style: str('style') || style,
                stylePackId: str('stylePackId') || stylePackId,
                platform: str('platform') || platform,
                platformPackId: resolvedPlatformPackIdRef.current,
              });
            }
          }
          setDraftInfo(null);
          return;
        }
        if (d.generating) {
          if (wizardRun.phase !== 'idle') {
            resetWizardPlanRun();
          }
          const restoredChars = num('chars');
          setBgChars(restoredChars);
          if (d.length === '短剧') {
            setResumePartial(true);
            setResumeChars(restoredChars);
          } else {
            if (typeof d.jobId === 'number') {
              jobIdRef.current = d.jobId;
            }
            setBg(true);
          }
          return;
        }
      } catch { /* 草稿损坏直接忽略 */ }
    } finally {
      setDraftHydrated(true);
    }
  }, [open]);

  const creationProfile = getCreationProfile(length);
  const isScript = creationProfile.form === 'script';
  const interviewMode = Boolean(initialExtras?.fromInterview);
  const resolvedPlatformPackId = platformPacks.find(
    (p) => p.id === platform || p.name === platform || (p.aliases ?? []).includes(platform),
  )?.id ?? '';
  resolvedPlatformPackIdRef.current = resolvedPlatformPackId;
  /** 短剧切回小说时恢复的篇幅：取首页 Dock 传入的那档，别硬写长篇 */
  const baseLength = initialLength && initialLength !== '短剧' ? initialLength : '长篇';
  // 短剧专属：单集时长（分钟）/ 总集数
  const [scriptDuration, setScriptDuration] = useState(initialCreationProfile.defaultMinutes || 3);
  const [scriptEpisodes, setScriptEpisodes] = useState(initialCreationProfile.defaultEpisodes || 60);  // 短剧：作品先秒建（骨架挂在作品下），生成后预览确认
  const [scriptStoryId, setScriptStoryId] = useState<number | null>(null);
  const [scriptOutline, setScriptOutline] = useState<WizardScriptOutline | null>(null);
  const [scriptGates, setScriptGates] = useState<{ name: string; ok: boolean; detail: string }[]>([]);
  // 生成中已输出字符数（进度封顶时展示真实进展）
  const [scriptChars, setScriptChars] = useState(0);
  const [scriptGenerating, setScriptGenerating] = useState(false);
  const [scriptProgress, setScriptProgress] = useState(0);

  // 还差哪些必填项 —— 主按钮禁用时把原因写出来。
  const missing = [
    !prompt.trim() && '一句话故事',
    !length && '形态',
    !platform && '平台',
    !genre && '题材',
    !audience && '读者',
    !viewpoint && '视角',
    !isScript && !wordCount && '每章字数',
    creationProfile.showChapterTarget && !totalChapters && '总章数',
  ].filter(Boolean) as string[];
  const ready = missing.length === 0;

  // ── 小说规划态从模块单例订阅，组件卸载后不中止流 ──
  const outline = wizardRun.outline;
  const outlineChars = wizardRun.chars;
  const mats = wizardRun.mats;
  const matsStatus = wizardRun.matsStatus;
  const matsLabel = wizardRun.matsLabel;
  const jobId = wizardRun.jobId;
  const [localGenError, setLocalGenError] = useState<string | null>(null);
  const genError = localGenError ?? wizardRun.error;
  const generating = isScript ? scriptGenerating : wizardRun.phase === 'running';
  const progress = isScript ? scriptProgress : wizardRun.progress;

  const [adjust, setAdjust] = useState('');
  const [creating, setCreating] = useState(false);
  const [autoWriteCount, setAutoWriteCount] = useState(initialExtras?.autoWriteCount ?? 1);
  // 短剧分集梗概折叠
  const [expandedEp, setExpandedEp] = useState<Set<number>>(new Set());
  const abortRef = useRef<AbortController | null>(null);
  const progressPaneRef = useRef<HTMLDivElement | null>(null);
  const jobIdRef = useRef<number | null>(null);

  // 状态变化即存草稿（含表单值与结果），关闭/刷新不丢。
  useEffect(() => {
    if (!open || !draftHydrated || bgPoll || bgPollRef.current) return;
    if (!isScript && wizardRun.phase === 'running') return;
    const draft = {
      prompt, genre, audience, length, platform, style, viewpoint, stylePackId, wordCount,
      protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
      scriptDuration, scriptEpisodes, scriptStoryId, customStyleConstraint,
      outline, scriptOutline,
      generating,
      chars: Math.max(outlineChars, scriptChars),
      jobId,
    };
    localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  }, [open, draftHydrated, isScript, wizardRun.phase, prompt, genre, audience, length, platform, style, viewpoint, stylePackId, wordCount,
      protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
      scriptDuration, scriptEpisodes, scriptStoryId, customStyleConstraint, outline, scriptOutline,
      generating, outlineChars, scriptChars, jobId]);

  const [bgPoll, setBgPoll] = useState(false);
  const [bgChars, setBgChars] = useState(0);
  const bgPollRef = useRef(false);
  const setBg = (v: boolean) => {
    bgPollRef.current = v;
    setBgPoll(v);
  };
  const handleClose = useCallback(() => {
    if (generating || bgPoll) {
      toast.info(`已转入后台，正在继续生成《${bookTitle.trim() || prompt.slice(0, 12) || '新书'}》的规划`, {
        description: '关闭弹窗后仍会继续推进；可随时从首页或右上角提示回到进度',
        action: onReopen ? { label: '回到进度', onClick: () => onReopen() } : undefined,
      });
    }
    onClose();
  }, [onClose, generating, bgPoll, bookTitle, prompt, onReopen]);

  const detachedRef = useRef(false);
  useEffect(() => {
    if (!open) {
      detachedRef.current = true;
      return;
    }
    detachedRef.current = false;
    return () => {
      detachedRef.current = true;
    };
  }, [open]);

  const [resumePartial, setResumePartial] = useState(false);
  const [resumeChars, setResumeChars] = useState(0);

  useEffect(() => {
    if (!bgPoll) return;
    let active = true;
    let checking = false;
    let finishedAt = 0;
    const check = async () => {
      if (checking) return;
      checking = true;
      try {
        const raw = localStorage.getItem(DRAFT_KEY);
        const d = raw ? (JSON.parse(raw) as Record<string, unknown>) : null;
        if (d?.outline) {
          const restored = d.outline as WizardOutline;
          hydrateWizardPlanRun(restored);
          startWizardMaterials({
            outline: restored,
            style,
            stylePackId,
            platform,
            platformPackId: resolvedPlatformPackIdRef.current,
          });
          setBg(false);
          return;
        }
        const chars = d && typeof d.chars === 'number' ? d.chars : 0;
        setBgChars((prev) => Math.max(prev, chars));
        const id = d && typeof d.jobId === 'number' ? d.jobId : jobIdRef.current;
        if (id !== null) {
          const job = await getGenerationJob(id);
          if (!active) return;
          if (typeof job.chars === 'number') {
            setBgChars((prev) => Math.max(prev, chars, job.chars));
          }
          if (job.status === 'failed' || job.status === 'cancelled') {
            setBg(false);
            setResumePartial(true);
            setResumeChars(chars);
            if (job.error) setLocalGenError(job.error);
            return;
          }
          if (job.status === 'succeeded') {
            if (!finishedAt) finishedAt = Date.now();
            if (Date.now() - finishedAt > 10_000) {
              setBg(false);
              setResumePartial(true);
              setResumeChars(chars);
              setLocalGenError('模型已完成，但本机未保存到规划结果，请重新生成');
            }
          } else {
            finishedAt = 0;
          }
        } else if (d && d.generating === false) {
          setBg(false);
          setResumePartial(true);
          setResumeChars(chars);
        }
      } catch {
        /* 状态接口暂时不可用，继续等待 */
      } finally {
        checking = false;
      }
    };
    const timer = window.setInterval(() => { void check(); }, 1500);
    return () => { active = false; window.clearInterval(timer); };
  }, [bgPoll, style, stylePackId, platform]);

  const progressActive = !outline && !scriptOutline && (generating || bgPoll);

  // 窄屏改成上下堆叠后，右栏不在首屏；展开完成时把进度带到视口里，
  // 作者仍可向上滚回已提交的设定。
  useEffect(() => {
    if (!open || !progressActive) return;
    if (!window.matchMedia?.('(max-width: 900px)').matches) return;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    const timer = window.setTimeout(() => {
      progressPaneRef.current?.scrollIntoView?.({
        block: 'start',
        behavior: reduced ? 'auto' : 'smooth',
      });
    }, reduced ? 0 : 380);
    return () => window.clearTimeout(timer);
  }, [open, progressActive]);

  const autoStartFiredRef = useRef(false);
  useEffect(() => {
    if (!open) {
      autoStartFiredRef.current = false;
      return;
    }
    if (!autoStart || autoStartFiredRef.current) return;
    if (!ready || outline || scriptOutline || generating || bgPoll || resumePartial || draftInfo) return;
    autoStartFiredRef.current = true;
    if (isScript) void genScriptOutline();
    else void genOutline('');
  });

  if (!open) return null;

  // 视图：点击生成后立刻进入结果页（转圈在结果页内，完成即填充）；
  // 重开时后台仍在跑（bgPoll）也直接进结果页——那里是接活的进度视图
  const view = outline || scriptOutline || generating || bgPoll ? 'result' : 'form';
  // 首次生成时把同一个弹窗横向展开成双栏：左侧保留已提交设定，右侧承接真实进度。
  const progressPane = view === 'result' && progressActive;

  // ── 短剧：秒建作品 → 流式生成骨架五件套 → 填充预览 ──
  const genScriptOutline = async () => {
    setScriptGenerating(true);
    // 取消可能仍在后台跑的旧流，避免双流互覆
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let storyId = scriptStoryId;
      if (!storyId) {
        toast.info('正在创建短剧作品…');
        const res = await createScript({
          title: bookTitle.trim() || undefined,
          prompt: prompt.trim(),
          genre: genre || '',
          episodes: scriptEpisodes,
          minutes_per_episode: scriptDuration,
        });
        storyId = res.story.id;
        setScriptStoryId(storyId);
      }
      let acc = '';
      for await (const ev of streamScriptOutline(storyId, ctrl.signal)) {
        if (ev.event === 'delta' && ev.data) {
          acc += String(ev.data);
          setScriptChars(acc.length);
        } else if (ev.event === 'progress') {
          const p = Number(ev.data);
          if (Number.isFinite(p)) setScriptProgress((prev) => Math.max(prev, Math.min(95, p)));
        } else if (ev.event === 'gates') {
          setScriptGates(Array.isArray(ev.data) ? (ev.data as { name: string; ok: boolean; detail: string }[]) : []);
        }
      }
      setScriptProgress(85);
      for (let i = 0; i < 40; i++) {
        const so = await getScriptOutline(storyId);
        if (!so.pending) {
          setScriptOutline(so.outline as unknown as WizardScriptOutline);
          setScriptProgress(100);
          setAdjust('');
          localStorage.setItem(DRAFT_KEY, JSON.stringify({
            prompt, genre, audience, length, platform, style, viewpoint, wordCount,
            protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
            scriptDuration, scriptEpisodes, scriptStoryId: storyId,
            scriptOutline: so.outline as unknown as WizardScriptOutline,
          }));
          if (detachedRef.current) {
            toast.success('短剧骨架已生成完成，重新打开向导即可查看');
          }
          return;
        }
        await new Promise((r) => setTimeout(r, 3000));
      }
      throw new Error('骨架生成较慢（60 集约 3-8 分钟），请稍后再试');
    } catch (err) {
      if ((err as Error)?.name !== 'AbortError') {
        toast.error('短剧骨架生成失败', {
          description: err instanceof Error ? err.message : '请重试',
        });
      }
    } finally {
      setScriptGenerating(false);
    }
  };

  const genOutline = async (adjustText: string) => {
    setLocalGenError(null);
    const promptText = marketContext
      ? `${prompt}\n\n【市场扫榜拆解参考——请吸收其结构方法论，但设定必须原创】${marketContext}`
      : prompt;
    await startWizardPlanRun({
      payload: {
        prompt: promptText,
        genre,
        audience,
        length,
        style,
        protagonist,
        opening: openingHook || initialExtras?.openingHook || '',
        title: bookTitle,
        viewpoint,
        word_count: wordCount,
        adjust: adjustText,
        platform,
        golden_finger: goldenFinger,
        reference_work: referenceWork,
        total_chapters: totalChapters,
        style_pack_id: stylePackId || undefined,
        platform_pack_id: resolvedPlatformPackId || undefined,
        interview: initialExtras?.interview,
      },
      interview: initialExtras?.interview,
      draftMeta: {
        prompt, genre, audience, length, platform, style, viewpoint, stylePackId, wordCount,
        protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
        scriptDuration, scriptEpisodes, scriptStoryId, customStyleConstraint,
      },
      materialsArgs: {
        style,
        stylePackId,
        platform,
        platformPackId: resolvedPlatformPackId,
      },
      isModalMounted: () => open && !detachedRef.current,
      onDraftReady: () => setAdjust(''),
      onSuccessToast: (data) => {
        toast.success('《' + (data.title || creationProfile.resultTitle) + '》已生成完成，重新打开向导即可查看');
      },
      onErrorToast: (msg) => {
        toast.error('概要生成失败', { description: msg });
      },
    });
  };

  const onNext = () => {
    if (!ready) return;
    if (isScript) void genScriptOutline();
    else void genOutline('');
  };

  const onAdjust = () => {
    if (!adjust.trim()) return;
    if (isScript && scriptOutline) {
      // 短剧：重新生成骨架
      void genScriptOutline();
      return;
    }
    void genOutline(adjust.trim());
  };

  const confirmOutline = async () => {
    if (!outline) return;
    setCreating(true);
    try {
      const styleChangedSinceMaterials = Boolean(
        wizardRun.matsStyle
        && (wizardRun.matsStyle.style !== style || wizardRun.matsStyle.stylePackId !== stylePackId),
      );
      // 创作材料已就绪直接携带（零重复生成）；若还在预生成中则不卡弹窗按钮，
      // 立即中止前端预生成流并由后端 story_bootstrap 在后台补齐。
      const readyMaterials = styleChangedSinceMaterials ? null : mats;
      clearDraft();
      await onConfirm(
        finalizeBible(
          mergeInterviewBible(outline, initialExtras?.interview),
          {
            wordsPerChapter: wordCount,
            totalChapters: creationProfile.showChapterTarget ? totalChapters : 0,
            platform,
            goldenFinger,
            referenceWork,
          },
        ),
        readyMaterials,
        undefined,
        undefined,
        {
          genre, audience, length: creationProfile.label, prompt,
          style_pack_id: stylePackId,
          platform_pack_id: resolvedPlatformPackId,
          platform,
          word_count: wordCount,
          total_chapters: creationProfile.showChapterTarget ? totalChapters : 0,
          perspective: viewpoint,
          auto_write_chapters: autoWriteCount,
          ...(customStyleConstraint ? { custom_style_constraint: customStyleConstraint } : {}),
        },
      );
    } finally {
      setCreating(false);
    }
  };

  const tag = (label: string | number, on: boolean, onClick: () => void) => (
    <button key={label} type="button" onClick={onClick} aria-pressed={on} className={`hwz-tag${on ? ' on' : ''}`}>
      {label}
    </button>
  );

  // bible 固化（每章字数 / 平台 / 金手指 / 参考作品）已抽到 lib/plan/bible.ts，
  // 与扫榜建书（MarketFlow）共用同一实现，避免两条建书路径的写作资产漂移。
  // 调用点见下方 onConfirm。

  // 选中的包要能当场看见「会被怎么执行」：只给胶囊不给规则，作者不知道
  // 自己选了什么，也不信这些规则真进了写作链路。
  const activeStylePack = stylePacks.find((p) => p.name === style || p.id === style)
    ?? stylePacks.find((p) => p.id === stylePackId);
  const matsStyleChanged = Boolean(
    wizardRun.matsStyle
    && (wizardRun.matsStyle.style !== style || wizardRun.matsStyle.stylePackId !== stylePackId),
  );
  const activePlatformPack = platformPacks.find((p) => p.id === resolvedPlatformPackId);
  const wordRange = activePlatformPack?.params?.chapter_words ?? activeStylePack?.params?.chapter_words;
  const styleOptions = stylePacks.length
    ? stylePacks.map((pack) => ({
        label: pack.name,
        id: pack.id,
        layer: pack.layer ?? 'genre',
        featured: Boolean(pack.featured),
      }))
    : STYLES.map((label) => ({ label, id: '', layer: 'genre' as const, featured: false }));
  const featuredStyleOptions = styleOptions.some((option) => option.featured)
    ? styleOptions.filter((option) => option.featured)
    : styleOptions.filter((option) => option.layer === 'voice');
  const secondaryStyleOptions = styleOptions.filter(
    (option) => !featuredStyleOptions.some((f) => (f.id || f.label) === (option.id || option.label)),
  );
  return (
    <AppModal
      title={progressPane ? creationProfile.progressTitle : view === 'form' ? '说说你的想法' : creationProfile.resultTitle}
      description={progressPane
        ? '左侧是本次提交的设定，右侧会实时显示整理进度。'
        : view === 'form' ? '选好创作方向，懒懒陪你整理设定和大纲。' : '核对规划后，再开始写作。生成中的任务可以转入后台。'}
      mascot
      size="4xl"
      variant="center"
      onClose={handleClose}
      closeDisabled={creating}
      escapeDisabled={generating}
      className={[
        'popup-wizard',
        view === 'form' && !progressPane ? 'popup-wizard-form' : '',
        progressPane ? 'popup-wizard-progress' : '',
      ].filter(Boolean).join(' ')}
      actions={view === 'form' || progressPane ? (
        <div className="hwz-meta-summary" aria-label="首页已选创作方向">
          <span className="hwz-meta-label">首页已选</span>
          <span className="hwz-meta-chip">读者 <b>{audience}</b></span>
          <span className="hwz-meta-chip">篇幅 <b>{creationProfile.label}</b></span>
          <span className="hwz-meta-chip">题材 <b>{genre}</b></span>
          <span className="hwz-meta-chip">视角 <b>{viewpoint}</b></span>
        </div>
      ) : undefined}
      footer={progressPane ? undefined : (
        <div className="hwz-foot">
          {view === 'result' && !isScript && outline && (
            <span className="hwz-foot-stat">
              {creating ? (
                <>
                  <Loader2 size={13} className="animate-spin" />
                  <span className="txt">
                    {mats ? '正在创建作品…' : '正在创建作品，创作材料交由后台补齐…'}
                  </span>
                </>
              ) : matsStyleChanged ? (
                <>
                  <i className="dot wait" />
                  <span className="txt">写章文风已改，创作材料会在建书后按新文风由后台补齐</span>
                </>
              ) : matsStatus === 'running' ? (
                <>
                  <Loader2 size={13} className="animate-spin" />
                  <span className="txt">
                    {matsLabel || '正在后台预生成创作材料'}——可直接建书，未完部分由服务端自动补齐
                  </span>
                </>
              ) : matsStatus === 'done' ? (
                <>
                  <i className="dot" />
                  <span className="txt">创作材料已就绪（角色DNA · 情绪节拍表），展开完整规划可查看</span>
                </>
              ) : matsStatus === 'failed' ? (
                <>
                  <i className="dot wait" />
                  <span className="txt">创作材料预生成未完成，创建时自动补齐</span>
                </>
              ) : null}
            </span>
          )}
          {view === 'form' && (
            <button
              className="hv2-cta hwz-cta w-full"
              onClick={onNext}
              disabled={!ready}
              title={ready ? undefined : `还差：${missing.join('、')}`}
            >
              {ready
                ? creationProfile.cta
                : `还差：${missing.join('、')}`}
            </button>
          )}
          {view === 'result' && isScript && scriptOutline && (
            <button
              className="hv2-cta hwz-cta"
              style={{ marginLeft: 'auto' }}
              onClick={() => {
                if (scriptStoryId == null) {
                  toast.error('短剧作品尚未创建');
                  return;
                }
                clearDraft();
                onConfirm(undefined as unknown as WizardOutline, null, scriptOutline, scriptStoryId);
              }}
            >
              没问题，开始写短剧
            </button>
          )}
          {view === 'result' && !isScript && outline && (
            <div className="hwz-plan-style" role="group" aria-label="写章文风">
              <span className="hwz-auto-write-label">写章文风</span>
              <Popover.Root open={styleMoreOpen} onOpenChange={setStyleMoreOpen}>
                <Popover.Trigger asChild>
                  <button
                    type="button"
                    className="hwz-tag hwz-plan-style-trigger"
                    aria-haspopup="menu"
                  >
                    <span className="text-[11px] font-medium text-stone-500">
                      {customStyleConstraint
                        ? `样章复刻：${String(customStyleConstraint.tone || '已提取')}`
                        : (style || '不指定')}
                    </span>
                    <ChevronDown size={13} aria-hidden="true" />
                  </button>
                </Popover.Trigger>
                <Popover.Content
                  className="hwz-style-menu hwz-plan-style-menu"
                  role="menu"
                  aria-label="写章文风"
                  align="start"
                  side="top"
                  sideOffset={7}
                  collisionPadding={24}
                >
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={!style && !customStyleConstraint}
                    className={`hwz-tag${!style && !customStyleConstraint ? ' on' : ''}`}
                    onClick={() => {
                      setStyle('');
                      setStylePackId('');
                      setCustomStyleConstraint(null);
                      setStyleMoreOpen(false);
                    }}
                  >
                    不指定
                  </button>
                  {featuredStyleOptions.length > 0 && (
                    <div className="px-2 pt-2 text-[11px] font-semibold uppercase tracking-[0.12em] text-stone-400">
                      精选声线
                    </div>
                  )}
                  {featuredStyleOptions.map((option) => (
                    <button
                      key={option.id || option.label}
                      type="button"
                      role="menuitemradio"
                      aria-checked={!customStyleConstraint && style === option.label}
                      className={`hwz-tag${!customStyleConstraint && style === option.label ? ' on' : ''}`}
                      onClick={() => {
                        setCustomStyleConstraint(null);
                        setStyle(option.label);
                        setStylePackId(option.id);
                        setStyleMoreOpen(false);
                      }}
                    >
                      {option.label}
                    </button>
                  ))}
                  {secondaryStyleOptions.length > 0 && (
                    <div className="px-2 pt-3 text-[11px] font-semibold uppercase tracking-[0.12em] text-stone-400">
                      题材 / 方法 / 格式
                    </div>
                  )}
                  {secondaryStyleOptions.map((option) => (
                    <button
                      key={option.id || option.label}
                      type="button"
                      role="menuitemradio"
                      aria-checked={!customStyleConstraint && style === option.label}
                      className={`hwz-tag${!customStyleConstraint && style === option.label ? ' on' : ''}`}
                      onClick={() => {
                        setCustomStyleConstraint(null);
                        setStyle(option.label);
                        setStylePackId(option.id);
                        setStyleMoreOpen(false);
                      }}
                    >
                      {option.label}
                    </button>
                  ))}
                </Popover.Content>
              </Popover.Root>
              <span className="hwz-note">只影响写章，不重排规划</span>
            </div>
          )}
          {view === 'result' && !isScript && outline && (
            <div className="hwz-auto-write" role="group" aria-label="建书后自动写作范围">
              <span className="hwz-auto-write-label">开写</span>
              {AUTO_WRITE_COUNTS.map((count) => (
                <button
                  key={count}
                  type="button"
                  aria-pressed={autoWriteCount === count}
                  aria-label={count === 0 ? '仅建书' : `写前${count}章`}
                  title={count === 0 ? '仅建书不代写正文，直接进第 1 章手动开写' : `建书后自动连续写作前 ${count} 章`}
                  disabled={creating}
                  onClick={() => setAutoWriteCount(count)}
                >
                  {count === 0 ? '仅建书' : `${count}章`}
                </button>
              ))}
            </div>
          )}
          {view === 'result' && !isScript && outline && (
            <button
              className="hv2-cta hwz-cta"
              disabled={creating}
              onClick={() => { void confirmOutline(); }}
            >
              {creating && <Loader2 size={15} className="animate-spin" />}
              {creating
                ? '正在创建作品…'
                : autoWriteCount === 0 ? '确认建书，进入写作页' : '没问题，开始写正文'}
            </button>
          )}
        </div>
      )}
    >
        <ModalStepTransition
          // 生成中仍沿用 form 这个 key：左表单不能退出重挂，只让右进度栏展开。
          step={progressPane ? 'form' : view}
          direction="forward"
          layout={!progressPane}
        >
          <div className="hwz-body">
          {/* ═══ 步骤1：需求表单（单弹窗） ═══ */}
          {(view === 'form' || progressPane) && (
            <fieldset className="hwz-form-pane" disabled={progressPane}>
              <>
              {genError && (
                /* 失败态：内联常驻错误卡（真实上游原因），可改参数后原地重试 */
                <div className="mb-3 w-full rounded-xl border border-red-200 bg-red-50 px-4 py-3">
                  <div className="text-sm font-semibold text-red-700">{creationProfile.resultTitle}生成失败</div>
                  <div className="mt-1 text-xs leading-relaxed text-red-600">{genError}</div>
                  <button
                    type="button"
                    className="mt-2 text-xs font-medium text-red-700 underline underline-offset-2 hover:text-red-800"
                    onClick={() => { setLocalGenError(null); void genOutline(adjust); }}
                  >
                    重试生成
                  </button>
                </div>
              )}
              {marketContext && (
                <div className="hwz-draftbar" role="status">
                  <span>已注入市场扫榜拆解参考：爽感骨架与避坑结论会影响本次规划（可在下方改需求）</span>
                </div>
              )}
              {resumePartial && (
                <div className="hwz-draftbar" role="status">
                  <span>
                    {isScript
                      ? `上次《${bookTitle || prompt.slice(0, 12) || '你的规划'}》的生成可能仍在后台进行，请先确认任务状态`
                      : `上次《${bookTitle || prompt.slice(0, 12) || '你的规划'}》的任务已结束，但没有可恢复的结果`}
                    {resumeChars > 0 ? `（已输出 ${resumeChars.toLocaleString()} 字）` : ''}
                  </span>
                  <button
                    className="hwz-draft-btn"
                    onClick={() => {
                      setResumePartial(false);
                      if (isScript) void genScriptOutline();
                      else void genOutline('');
                    }}
                  >
                    立即重新生成
                  </button>
                  <button
                    className="hwz-draft-btn ghost"
                    onClick={() => {
                      setResumePartial(false);
                      // 丢弃同时取消后台还在跑的流，否则完成后会重新落盘
                      abortRef.current?.abort();
                      clearDraft();
                    }}
                  >
                    丢弃
                  </button>
                </div>
              )}
              {draftInfo && (
                <div className="hwz-draftbar" role="status">
                  <span>
                    上次的规划《{draftInfo.title}》还没确认
                    {draftInfo.scriptOutline ? '（作品已建，骨架已生成）' : '（生成结果已保留）'}
                  </span>
                  <button className="hwz-draft-btn" onClick={restoreDraft}>恢复</button>
                  <button className="hwz-draft-btn ghost" onClick={clearDraft}>丢弃</button>
                </div>
              )}
              <div>
                <div className="hwz-label">
                  一句话描述你想写的故事 <span className="req">*</span>
                </div>
                <textarea
                  aria-label="故事想法"
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  autoFocus
                  placeholder="例：深夜电台主播每晚都会接到一个来自十年前的听众来电…"
                  className="hwz-ta"
                />
                {!interviewMode && !isScript && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5" role="group" aria-label="开篇切入方式">
                    <span className="text-[11px] font-medium text-stone-500">开篇怎么抓人：</span>
                    {[
                      '直接冲突对话开局',
                      '异常物品或危机切入',
                      '身份或关系反差亮相',
                      '日常烟火带出暗线',
                    ].map((presetHook) => tag(
                      presetHook,
                      openingHook === presetHook,
                      () => setOpeningHook(openingHook === presetHook ? '' : presetHook),
                    ))}
                  </div>
                )}
              </div>

              {/* 篇幅/题材/读者由首页 Dock 带进来，这里只留必须单独决定的形态与平台。
                  访谈入口下这些是建书时已经选定的硬约束，不再允许在规划阶段改形态。 */}
              {interviewMode ? (
                <div className="hwz-note">
                  形态：{creationProfile.label}（建书时已选，锁定）· {creationProfile.structureLabel}
                </div>
              ) : (
                <div className="hwz-row">
                  <div className="hwz-group">
                    <span className="gl">形态</span>
                    {tag('小说', !isScript, () => {
                      if (isScript) setLength(baseLength);
                    })}
                    {tag('短剧', isScript, () => {
                      if (isScript) return;
                      setLength('短剧');
                      setPlatform('');
                    })}
                    <span className="hwz-note" style={{ marginLeft: 8 }}>
                      {isScript ? '按短剧规则：平台 / 单集时长 / 集数' : creationProfile.structureLabel}
                    </span>
                  </div>
                </div>
              )}

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">平台*</span>
                  {(isScript ? SCRIPT_PLATFORMS : PLATFORMS).map((p) => tag(p, platform === p, () => setPlatform(p)))}
                </div>
              </div>

              <section className="hwz-settings">
                <div className="hwz-settings-head">
                  <strong>写作设定</strong>
                  <span>文风在开写前选</span>
                </div>
                <div className="hwz-settings-body">
                    <div className="hwz-row">
                      <div className="hwz-group w-full flex-col items-start gap-2">
                        <div className="flex w-full items-center justify-between gap-2">
                          <span className="gl">规划参考文风</span>
                          <span className="hwz-note">
                            可直接选精选声线，或贴一段样章让懒懒学它的写法
                          </span>
                        </div>
                        <StyleMatchPicker
                          style={style}
                          stylePackId={stylePackId}
                          stylePacks={stylePacks}
                          activeStylePack={activeStylePack}
                          customStyleConstraint={customStyleConstraint}
                          onSelectPack={(pack) => {
                            setStyle(pack.name);
                            setStylePackId(pack.id);
                          }}
                          onClearPack={() => {
                            setStyle('');
                            setStylePackId('');
                          }}
                          onCustomStyleChange={applyCustomStyle}
                        />
                      </div>
                    </div>
                    <div className="hwz-row">
                      <div className="hwz-group">
                        <span className="gl">视角 <span className="req">*</span></span>
                        {interviewMode ? (
                          <span className="hwz-tag on" aria-disabled="true">{viewpoint}（建书时已选）</span>
                        ) : (
                          VIEWPOINTS.map((v) => tag(v, viewpoint === v, () => setViewpoint(viewpoint === v ? '' : v)))
                        )}
                      </div>
                    </div>
                    <div className="hwz-row">
                      {isScript ? (
                        <>
                          <div className="hwz-group">
                            <span className="gl">单集时长 <span className="req">*</span></span>
                            {SCRIPT_DURATIONS.map((d) => tag(`${d}分钟`, scriptDuration === d, () => setScriptDuration(d)))}
                          </div>
                          <div className="hwz-group" style={{ marginLeft: 18 }}>
                            <span className="gl">总集数 <span className="req">*</span></span>
                            {SCRIPT_EPISODE_COUNTS.map((n) => tag(`${n}集`, scriptEpisodes === n, () => setScriptEpisodes(n)))}
                          </div>
                        </>
                      ) : (
                        <>
                          <div className="hwz-group">
                            <span className="gl">每章字数 <span className="req">*</span></span>
                            {WORD_COUNTS.map((w) => tag(w, wordCount === w, () => setWordCount(wordCount === w ? 0 : w)))}
                            <input
                              type="number"
                              min={500}
                              max={20000}
                              value={wordCount && !WORD_COUNTS.includes(wordCount) ? wordCount : ''}
                              onChange={(e) => setWordCount(Number(e.target.value) || 0)}
                              placeholder="自定义"
                              className="h-7 w-20 rounded-lg border border-stone-200 bg-white px-2 text-xs outline-none transition focus:border-emerald-400"
                            />
                            <span className="hwz-note" style={{ marginLeft: 6 }}>
                              AI 按每章 {wordCount || '未设'} 字 ±200 字执行（可后改）
                            </span>
                          </div>
                          {creationProfile.showChapterTarget && (
                            <div className="hwz-group">
                              <span className="gl">总章数 <span className="req">*</span></span>
                              <input
                                type="number"
                                min={1}
                                max={3000}
                                value={totalChapters || ''}
                                onChange={(e) => setTotalChapters(Number(e.target.value) || 0)}
                                placeholder="如：1000"
                                className="h-7 w-20 rounded-lg border border-stone-200 bg-white px-2 text-xs outline-none transition focus:border-emerald-400"
                              />
                            </div>
                          )}
                        </>
                      )}
                    </div>
                    {!isScript && creationProfile.totalWords && (
                      <div className="hwz-note">
                        篇幅口径：{creationProfile.label}{' '}
                        {Math.round(creationProfile.totalWords[0] / 10_000)}-
                        {Math.round(creationProfile.totalWords[1] / 10_000)} 万字，
                        {creationProfile.chapters
                          ? `建议 ${creationProfile.chapters[0]}-${creationProfile.chapters[1]} 章`
                          : ''}
                      </div>
                    )}
                     {((!customStyleConstraint && activeStylePack) || wordRange) && (
                       <div className="rounded-lg bg-stone-50 px-3 py-2 text-[11px] leading-relaxed text-stone-500">
                         {!customStyleConstraint && activeStylePack && (
                           <>
                             <div>
                               <span className="font-medium text-stone-700">{activeStylePack.name}</span>
                               {activeStylePack.desc ? <span> · {activeStylePack.desc}</span> : null}
                             </div>
                             {(activeStylePack.instructions ?? []).slice(0, 3).map((rule) => (
                               <div key={rule} className="truncate" title={rule}>· {rule}</div>
                             ))}
                           </>
                         )}
                         {wordRange && (
                           <div>
                             · 平台建议每章 {wordRange[0]}-{wordRange[1]} 字
                             {wordCount && (wordCount < wordRange[0] || wordCount > wordRange[1])
                               ? '（当前设置偏离该区间）'
                               : ''}
                           </div>
                         )}
                       </div>
                     )}
                </div>
              </section>
              <div className="hwz-note">填得越具体，AI 写得越准。只填一句话也能跑。</div>
              </>
            </fieldset>
          )}

          {/* ═══ 结果页：三区块（概要 / 人物与设定 / 卷章大纲）═ ═ */}
          {view === 'result' && (
            <div ref={progressPaneRef} className="hwz-result-pane">
              {progressPane && (
                <div className="hwz-progress-heading">
                  <span className="hwz-progress-spinner" aria-hidden="true">
                    <Loader2 size={18} className="animate-spin" />
                  </span>
                  <div>
                    <strong>{creationProfile.progressTitle}</strong>
                    <p>{isScript ? '右侧会按五件套完成度实时推进。' : '右侧会实时显示连接、输出与落盘进度。'}</p>
                  </div>
                </div>
              )}
              <>
              {isScript ? (
                !scriptOutline ? (
                  <ProgressBlock
                    title="AI 正在生成你的短剧骨架"
                    hint={`已生成 ${scriptChars.toLocaleString()} 字 · 进度按已完成的五件套组件计算（约 2-8 分钟）`}
                    progress={progress}
                    onAbort={() => {
                      abortRef.current?.abort();
                      setScriptGenerating(false);
                    }}
                  />
                ) : (
                  <div className="hwz-two-col">
                    {/* 左：剧眼 + 人物 / 场景 / 爽点 */}
                    <div className="hwz-col">
                      <h3 className="hwz-title">{scriptOutline.source || '未命名短剧'}</h3>
                      <p className="hwz-stylenote">
                        {String(scriptOutline.params?.episodes ?? '')}集 ×{String(scriptOutline.params?.minutesPerEpisode ?? '')}分钟
                        {String(scriptOutline.params?.genre ?? '') ? ` · ${String(scriptOutline.params?.genre)}` : ''}
                      </p>
                      {scriptGates.length > 0 && (
                        <p className="hwz-note text-emerald-700">
                          质量门 {scriptGates.filter((g) => g.ok).length}/{scriptGates.length} 通过
                          {scriptGates.filter((g) => !g.ok).map((g) => (
                            <span key={g.name} className="text-amber-700"> · {g.name}</span>
                          ))}
                        </p>
                      )}
                      {scriptOutline.adaptation?.core && (
                        <div className="hwz-premise">
                          <div className="pl">剧眼</div>
                          <p>{scriptOutline.adaptation.core}</p>
                        </div>
                      )}
                      <div className="mt-3 hwz-sec">人物表</div>
                      <div className="hwz-cards">
                        {(scriptOutline.characters ?? []).map((c, i) => (
                          <div key={i} className="hwz-card">
                            <div className="cl">
                              {c.name}
                              {c.tier && <span className="hwz-note"> · {c.tier}</span>}
                            </div>
                            {c.role && <p>{c.role}</p>}
                            {c.arc && <p className="hwz-note">弧：{c.arc}</p>}
                          </div>
                        ))}
                      </div>
                      <div className="mt-3 hwz-sec">场景表</div>
                      <div className="hwz-cards">
                        {(scriptOutline.scenes ?? []).map((s, i) => (
                          <div key={i} className="hwz-card">
                            <div className="cl">{s.name}{s.primary ? '（主）' : ''}</div>
                          </div>
                        ))}
                      </div>
                      <div className="mt-3 hwz-sec">爽点表</div>
                      <div className="hwz-cards">
                        {(scriptOutline.beats ?? []).map((b, i) => (
                          <div key={i} className="hwz-card">
                            <div className="cl">第{b.episode}集 [{b.type}] {b.weight === 'major' ? '大' : '小'}</div>
                            <p>{b.setup} → {b.payoff}</p>
                          </div>
                        ))}
                      </div>
                    </div>

                    {/* 右：分集梗概（三栏，可折叠） */}
                    <div className="hwz-col">
                      <div className="hwz-sec">分集梗概（三栏：梗概 / 钩子 / 悬念）</div>
                      <div className="hwz-cards">
                        {(scriptOutline.episodes ?? []).map((e, ei) => {
                          const epOpen = expandedEp.has(ei);
                          return (
                            <div key={ei} className="hwz-vol">
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedEp((prev) => {
                                    const n = new Set(prev);
                                    if (n.has(ei)) n.delete(ei);
                                    else n.add(ei);
                                    return n;
                                  })
                                }
                              >
                                {epOpen ? <ChevronDown size={14} className="text-stone-400" /> : <ChevronRight size={14} className="text-stone-400" />}
                                <span className="vn">第{e.ep}集</span>
                                <span className="vc">{e.hook ? '有钩子' : ''}</span>
                              </button>
                              {epOpen && (
                                <div className="px-3 pb-2 text-xs leading-5 text-stone-600 space-y-1">
                                  <p>{e.synopsis}</p>
                                  <p className="text-emerald-700">钩子：{e.hook}</p>
                                  <p className="text-stone-500">悬念：{e.suspense}</p>
                                  <p className="text-[11px] text-stone-400">场景 {e.sceneIds?.join('、')} · 角色 {e.characterIds?.join('、')}</p>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                      <div className="hwz-adjust mt-3">
                        <input
                          value={adjust}
                          onChange={(e) => setAdjust(e.target.value)}
                          placeholder="想调整的地方，如：男主角改成女主，开头改成雨夜退婚"
                          className="hwz-input"
                        />
                        <button className="hv2-ghost" onClick={onAdjust} disabled={!adjust.trim() || generating}>
                          {generating ? <Loader2 size={13} className="animate-spin" /> : '重新生成骨架'}
                        </button>
                      </div>
                    </div>
                  </div>
                )
              ) : !outline ? (
                bgPoll ? (
                  <PlanProgress
                    chars={bgChars}
                    parsed={progress >= 95}
                    background
                    onBackground={handleClose}
                  />
                ) : (
                  <PlanProgress
                    chars={outlineChars}
                    parsed={progress >= 95}
                    stage={wizardRun.stage}
                    stageLabel={wizardRun.stageLabel}
                    onBackground={handleClose}
                    onCancel={() => {
                      abortRef.current?.abort();
                      setScriptGenerating(false);
                      resetWizardPlanRun();
                    }}
                  />
                )
              ) : (
                <>
                  {/* 结果页再生成失败也要有常驻反馈：错误卡此前只在表单视图渲染，
                      作者在结果页点「带着调整重新生成」失败时对着旧结果一无所知
                      （2026-09-27 浏览器实测抓到）。失败不清旧结果，可原地重试。 */}
                  {genError && (
                    <div className="mb-3 w-full rounded-xl border border-red-200 bg-red-50 px-4 py-3">
                      <div className="text-sm font-semibold text-red-700">{creationProfile.resultTitle}生成失败</div>
                      <div className="mt-1 text-xs leading-relaxed text-red-600">{genError}</div>
                      <button
                        type="button"
                        className="mt-2 text-xs font-medium text-red-700 underline underline-offset-2 hover:text-red-800"
                        onClick={() => { setLocalGenError(null); void genOutline(adjust); }}
                      >
                        重试生成
                      </button>
                    </div>
                  )}
                  <PlanResultView
                    outline={outline}
                    meta={{ length: creationProfile.label, genre, audience, viewpoint, platform, wordsPerChapter: wordCount }}
                    materials={mats}
                    onUpdateOutline={(next) => {
                      patchWizardOutline(next);
                      try {
                        const raw = localStorage.getItem(DRAFT_KEY);
                        const parsed = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
                        localStorage.setItem(DRAFT_KEY, JSON.stringify({ ...parsed, outline: next }));
                      } catch { /* 草稿写入失败不阻塞本地编辑 */ }
                    }}
                  />
                  <section className="hwz-adjust-card" aria-labelledby="hwz-adjust-title" aria-busy={generating}>
                    <div className="hwz-adjust-head">
                      <span className="hwz-adjust-icon" aria-hidden="true">
                        <SlidersHorizontal size={17} />
                      </span>
                      <div className="hwz-adjust-copy">
                        <h4 id="hwz-adjust-title">微调这一版</h4>
                        <p>沿用已填设定，只按新的要求重写规划。</p>
                      </div>
                      <span className="hwz-adjust-cost" title="重新生成会消耗一次模型生成额度">
                        重新生成 1 版
                      </span>
                    </div>

                    <div className="hwz-adjust-compose">
                      <input
                        value={adjust}
                        onChange={(e) => setAdjust(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            onAdjust();
                          }
                        }}
                        placeholder="例如：女主戏份再重一点，前三章直接进主线…"
                        aria-label="规划微调要求"
                        autoComplete="off"
                        className="hwz-input"
                      />
                      <button
                        type="button"
                        className="hwz-adjust-submit"
                        onClick={onAdjust}
                        disabled={!adjust.trim() || generating}
                      >
                        {generating
                          ? <Loader2 size={14} className="animate-spin" />
                          : <RefreshCw size={14} />}
                        {generating ? '正在重新整理' : '重新整理规划'}
                      </button>
                    </div>

                    <p className="hwz-result-note">
                      <Info size={14} aria-hidden="true" />
                      <span>先创建第 1 章；其余章节会在正式写作时按这份大纲逐步创建，大纲不会丢。</span>
                    </p>
                  </section>
                </>
              )}
              </>
            </div>
          )}
          </div>
        </ModalStepTransition>

        {/* 底部：预生成状态靠左、主按钮靠右，同一行。
            状态条原先挂在 footer 外面、落在按钮下方，读起来像「必须先等它跑完才能点」，
            且吃不到内边距、压在面板圆角上——按钮其实一直可点，是位置把便利说成了门槛。 */}
    </AppModal>
  );
}
