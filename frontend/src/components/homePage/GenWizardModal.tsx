/**
 * AI 写作向导弹窗（步骤切换 + 大结果页）：
 * - 表单步骤：单弹窗，只说需求（表单）；编号已解耦（方案B 3.3）
 * - 点击生成 → 生成中视图（实时进度）
 * - 生成完 → 结果页（大弹窗）：② 概要+故事圣经+大纲（左右分栏）→ ③ DNA+节拍表（左右分栏）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { genMaterialsStream, genOutlineStream } from '../../lib/api/chapters';
import { parseSseError } from '../../lib/api/client';
import { extractJsonLoose } from '../../lib/jsonRepair';
import { createScript, getScriptOutline, streamScriptOutline } from '../../lib/api/scriptWriting';
import { saveStoryDraft } from '../../lib/api/storyDrafts';
import { getGenerationJob } from '../../lib/api/generationJobs';
import { LS_KEYS, lsSetString } from '../../lib/persist';
import '../home/v2/home-v2.css';
import {
  AUDIENCES,
  GENRES,
  LENGTHS,
  PLATFORMS,
  SCRIPT_DURATIONS,
  SCRIPT_EPISODE_COUNTS,
  SCRIPT_PLATFORMS,
  STYLES,
  VIEWPOINTS,
  WORD_COUNTS,
} from './genWizard/constants';
import { ProgressBlock, PlanProgress } from './genWizard/ProgressBlock';
import PlanResultView from './genWizard/PlanResultView';
import type { WizardBible, WizardOutline } from './genWizard/types';
import { finalizeBible } from '../../lib/plan/bible';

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
    meta?: { genre?: string; audience?: string; length?: string; prompt?: string },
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
  onClose,
  onReopen,
  onConfirm,
}: Props) {
  // ── 步骤1：需求表单 ──
  const [prompt, setPrompt] = useState(initialPrompt);
  const [genre, setGenre] = useState(initialGenre);
  const [audience, setAudience] = useState(initialAudience);
  const [length, setLength] = useState(initialLength);
  const [protagonist, setProtagonist] = useState(initialExtras?.protagonist ?? '');
  const [bookTitle, setBookTitle] = useState(initialExtras?.bookTitle ?? '');
  const [style, setStyle] = useState(initialExtras?.style ?? '');
  const [viewpoint, setViewpoint] = useState(initialExtras?.viewpoint ?? '');
  const [wordCount, setWordCount] = useState(initialExtras?.wordCount ?? 2000);
  const [platform, setPlatform] = useState(initialExtras?.platform ?? '');
  const [goldenFinger, setGoldenFinger] = useState(initialExtras?.goldenFinger ?? '');
  const [referenceWork, setReferenceWork] = useState('');
  const [totalChapters, setTotalChapters] = useState(initialExtras?.totalChapters ?? 0);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  // 题材自定义：热门胶囊之外可自由输入
  const [customGenreOpen, setCustomGenreOpen] = useState(false);
  const [customGenreVal, setCustomGenreVal] = useState('');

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
  }, []);

  const restoreDraft = useCallback(() => {
    if (!draftInfo) return;
    if (draftInfo.scriptOutline) {
      setScriptOutline(draftInfo.scriptOutline);
      if (draftInfo.scriptStoryId) setScriptStoryId(draftInfo.scriptStoryId);
    } else if (draftInfo.outline) {
      setOutline(draftInfo.outline);
      startMaterials(draftInfo.outline); // 恢复的规划同样补跑材料预生成
    }
    setDraftInfo(null);
  }, [draftInfo]);

  // 打开时：有草稿则提示可恢复（结果态直接续看，表单值自动回填）
  useEffect(() => {
    if (!open) return;
    // 扫榜候选预填入口：本次以预填为准，不恢复旧草稿（旧结果已云存档，不会丢）
    if (!resumeDraft && (marketContext || initialExtras)) return;
    try {
      const raw = localStorage.getItem(DRAFT_KEY);
      if (!raw) return;
      const d = JSON.parse(raw) as Record<string, unknown>;
      // 回填表单（用户上次填过什么，这次找回来）
      const str = (k: string) => typeof d[k] === 'string' ? (d[k] as string) : '';
      const num = (k: string) => typeof d[k] === 'number' ? (d[k] as number) : 0;
      if (str('prompt')) setPrompt(str('prompt'));
      if (str('genre')) setGenre(str('genre'));
      if (str('audience')) setAudience(str('audience'));
      if (str('length')) setLength(str('length'));
      if (str('platform')) setPlatform(str('platform'));
      if (str('style')) setStyle(str('style'));
      if (str('viewpoint')) setViewpoint(str('viewpoint'));
      if (num('wordCount')) setWordCount(num('wordCount'));
      if (str('protagonist')) setProtagonist(str('protagonist'));
      if (str('bookTitle')) setBookTitle(str('bookTitle'));
      if (str('goldenFinger')) setGoldenFinger(str('goldenFinger'));
      if (str('referenceWork')) setReferenceWork(str('referenceWork'));
      if (num('totalChapters')) setTotalChapters(num('totalChapters'));
      if (num('scriptDuration')) setScriptDuration(num('scriptDuration'));
      if (num('scriptEpisodes')) setScriptEpisodes(num('scriptEpisodes'));
      // 短剧作品已秒建：恢复 storyId，继续生成时复用同一作品（不重复创建）
      if (typeof d.scriptStoryId === 'number') setScriptStoryId(d.scriptStoryId);
      // 有未确认的规划结果 → 自动恢复并直达结果页（不重复生成、不重复花钱）
      const so = d.outline || d.scriptOutline;
      if (so) {
        if (d.scriptOutline) {
          setScriptOutline(d.scriptOutline as WizardScriptOutline);
          if (typeof d.scriptStoryId === 'number') setScriptStoryId(d.scriptStoryId);
        } else {
          const restored = d.outline as WizardOutline;
          setOutline(restored);
          // 恢复的草稿没有存材料：同样后台预生成，确认时即可随建书提交
          startMaterials(restored);
        }
        setDraftInfo(null);
        return;
      }
      // 上次生成到一半被关闭：小说规划接活视图（后台流还活着，轮询草稿显示实时
      // 进度、跑完自动出结果）；短剧走服务端任务，保持「继续生成」入口。
      if (d.generating) {
        if (d.length === '短剧') {
          setResumePartial(true);
          setResumeChars(typeof d.chars === 'number' ? d.chars : 0);
        } else {
          if (typeof d.jobId === 'number') {
            jobIdRef.current = d.jobId;
            setJobId(d.jobId);
          }
          setBg(true);
        }
        return;
      }
    } catch { /* 草稿损坏直接忽略 */ }
  }, [open]);

  const isScript = length === '短剧';
  // 短剧专属：单集时长（分钟）/ 总集数
  const [scriptDuration, setScriptDuration] = useState(3);
  const [scriptEpisodes, setScriptEpisodes] = useState(60);  // 短剧：作品先秒建（骨架挂在作品下），生成后预览确认
  const [scriptStoryId, setScriptStoryId] = useState<number | null>(null);
  const [scriptOutline, setScriptOutline] = useState<WizardScriptOutline | null>(null);
  const [scriptGates, setScriptGates] = useState<{ name: string; ok: boolean; detail: string }[]>([]);
  // 生成中已输出字符数（进度封顶时展示真实进展）
  const [scriptChars, setScriptChars] = useState(0);
  // 小说概要已输出字符数（真实字数，副文本展示）
  const [outlineChars, setOutlineChars] = useState(0);

  // 还差哪些必填项 —— 主按钮禁用时把原因写出来。
  // 此前只把按钮置灰：标签是**开关**（再点一下即取消选中），作者点掉一个就再也
  // 点不动生成，界面上没有任何解释（2026-09-22 实测连着卡了三次）。
  const missing = [
    !prompt.trim() && '一句话故事',
    !length && '作品类型',
    !platform && '平台/赛道',
    !genre && '题材',
    !audience && '读者',
  ].filter(Boolean) as string[];
  const ready = missing.length === 0;

  // ── 结果：概要+圣经+大纲 ──
  const [outline, setOutline] = useState<WizardOutline | null>(null);
  const [adjust, setAdjust] = useState('');
  // 建书请求进行中（按钮承载等待，不再点完就关弹窗、只留一个 toast）
  const [creating, setCreating] = useState(false);
  const [generating, setGenerating] = useState(false);
  // 生成失败的内联错误（不再只靠转瞬即逝的 toast；含真实上游原因）
  const [genError, setGenError] = useState<string | null>(null);
  // 短剧分集梗概折叠
  const [expandedEp, setExpandedEp] = useState<Set<number>>(new Set());
  const abortRef = useRef<AbortController | null>(null);
  const [jobId, setJobId] = useState<number | null>(null);
  const jobIdRef = useRef<number | null>(null);
  const matsRunRef = useRef(0);

  // ── 创作材料（角色DNA + 情绪节拍表）：大纲生成完自动后台预生成，随确认提交 ──
  // 设计（对齐 /api/ai/gen-materials 契约）：预览期用户阅读规划的同时并行生成材料，
  // 确认时已就绪 → apply-outline 直接带上，服务端不再重复生成；
  // 未就绪/失败 → 传 null，服务端兜底生成（与旧行为一致），绝不阻断确认。
  const [mats, setMats] = useState<{ dna: string; beats: string } | null>(null);
  const [matsStatus, setMatsStatus] = useState<'idle' | 'running' | 'done' | 'failed'>('idle');
  const [matsLabel, setMatsLabel] = useState('');

  // 进度只走真实信号：首token / 组件完成 / 解析 / 落盘。不做假地板（不伪造百分比）。
  const [progress, setProgress] = useState(0);

  // 状态变化即存草稿（含表单值与结果），关闭/刷新不丢。
  // 注意：必须放在上述所有 state 声明之后，依赖数组在渲染期求值，先于声明会触发 TDZ。
  useEffect(() => {
    // bgPoll 期间草稿由仍在跑的后台流接管（它每秒落活字数），
    // 本实例的状态（generating=false）会把它写成 false、毁掉「还在跑」标记
    if (!open || bgPoll || bgPollRef.current) return;
    const draft = {
      prompt, genre, audience, length, platform, style, viewpoint, wordCount,
      protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
      scriptDuration, scriptEpisodes, scriptStoryId,
      outline, scriptOutline,
      // 生成中途关闭也能找回：记录进行中标记与已生成字数
      generating,
      chars: Math.max(outlineChars, scriptChars),
      jobId,
    };
    localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  }, [open, prompt, genre, audience, length, platform, style, viewpoint, wordCount,
      protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
      scriptDuration, scriptEpisodes, scriptStoryId, outline, scriptOutline,
      generating, outlineChars, scriptChars, jobId]);

  const [bgPoll, setBgPoll] = useState(false);
  const [bgChars, setBgChars] = useState(0);
  // ref 是同镜相的：挂载同一帧里「恢复草稿 effect」先置 true，「写草稿 effect」
  // 后执行时就能看到它，不会把后台流刚写下的 generating:true 冲掉（实测踩过：
  // state 版本要下一帧才生效，草稿标记先被洗掉，轮询起来就断了）
  const bgPollRef = useRef(false);
  const setBg = (v: boolean) => {
    bgPollRef.current = v;
    setBgPoll(v);
  };
  // 生成中点击 X / 遮罩：只关闭弹窗，不中止任务。
  // 流与组件生命周期解耦，会继续在后台跑完并直接落盘草稿；
  // 关闭瞬间给一条 toast 告知去向 + 「回到进度」直达入口（此前是无声消失，
  // 用户不知道任务还在跑、也不知道去哪看——2026-09-25 用户实测反馈）。
  const handleClose = useCallback(() => {
    if (generating || bgPoll) {
      toast.info(`已转入后台，正在继续生成《${bookTitle.trim() || prompt.slice(0, 12) || '新书'}》的规划`, {
        description: '关闭弹窗后会继续；请保持网页打开，刷新或关闭标签页可能中断结果保存',
        action: onReopen ? { label: '回到进度', onClick: () => onReopen() } : undefined,
      });
    }
    onClose();
  }, [onClose, generating, bgPoll, bookTitle, prompt, onReopen]);

  // 「弹窗已不在前台」信号：父组件关闭 = 卸载，effect 清理里置位。
  // 仍在跑的流靠它知道自己该接管草稿的活进度落盘（挂载期间由下方草稿 effect 负责）。
  const detachedRef = useRef(false);
  useEffect(() => {
    if (!open) {
      detachedRef.current = true;
      return;
    }
    return () => {
      detachedRef.current = true;
    };
  }, [open]);
  const lastLiveRef = useRef(0);

  // 上次生成到一半被关闭 → 重开时给「继续生成」入口（短剧 / 流已死两种情况）
  const [resumePartial, setResumePartial] = useState(false);
  const [resumeChars, setResumeChars] = useState(0);

  // 小说规划的「后台仍在跑」接活视图：重开弹窗时轮询草稿（流每秒节流落盘字数，
  // 跑完落 outline）——还在跑就显示实时字数并自动收尾到结果页。不能以字数停顿
  // 推断失败：模型思考/排队时可能许久没有 delta，误判后重试会并发扣费。
  // 此前重开只有一句静态提示，
  // 后台跑完了它也不会变（2026-09-25 用户实测反馈）。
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
          setOutline(restored);
          startMaterials(restored); // 后台跑完的结果照样补跑材料预生成
          setBg(false);
          return;
        }
        const chars = d && typeof d.chars === 'number' ? d.chars : 0;
        setBgChars(chars);
        const id = d && typeof d.jobId === 'number' ? d.jobId : null;
        if (id !== null) {
          const job = await getGenerationJob(id);
          if (!active) return;
          if (job.status === 'failed' || job.status === 'cancelled') {
            setBg(false);
            setResumePartial(true);
            setResumeChars(chars);
            if (job.error) setGenError(job.error);
            return;
          }
          if (job.status === 'succeeded') {
            // SSE 已在服务端结束，但旧弹窗还可能正在解析/落草稿；给它短暂收尾时间。
            if (!finishedAt) finishedAt = Date.now();
            if (Date.now() - finishedAt > 10_000) {
              setBg(false);
              setResumePartial(true);
              setResumeChars(chars);
              setGenError('模型已完成，但本机未保存到规划结果，请重新生成');
            }
          } else {
            finishedAt = 0;
          }
        } else if (d && d.generating === false) {
          // 老版无任务 ID 的草稿：只信流主动写下的结束状态，不猜字数停顿。
          setBg(false);
          setResumePartial(true);
          setResumeChars(chars);
        }
      } catch {
        // 状态接口或 localStorage 暂时不可用，不能把「查询失败」当成「任务停止」。
      } finally {
        checking = false;
      }
    };
    const timer = window.setInterval(() => { void check(); }, 1500);
    return () => { active = false; window.clearInterval(timer); };
  }, [bgPoll]);

  // ESC 关闭（生成中不关，防误触丢失观看进度；生成任务后端继续跑+草稿可恢复）
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !generating) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, generating, onClose]);

  if (!open) return null;

  // 视图：点击生成后立刻进入结果页（转圈在结果页内，完成即填充）；
  // 重开时后台仍在跑（bgPoll）也直接进结果页——那里是接活的进度视图
  const view = outline || scriptOutline || generating || bgPoll ? 'result' : 'form';

  // ── 短剧：秒建作品 → 流式生成骨架五件套 → 填充预览 ──
  const genScriptOutline = async () => {
    setGenerating(true);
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
          // 真实进度：后端按已输出的五件套组件推进（非估算）
          const p = Number(ev.data);
          if (Number.isFinite(p)) setProgress((prev) => Math.max(prev, Math.min(95, p)));
        } else if (ev.event === 'gates') {
          setScriptGates(Array.isArray(ev.data) ? (ev.data as { name: string; ok: boolean; detail: string }[]) : []);
        }
      }
      // 流结束：正文已生成完，进入质量门+落盘阶段
      setProgress(85);
      // 流结束 ≠ 生成完成：后端是后台任务模式（断连/页面热更都会继续跑），轮询等落盘
      for (let i = 0; i < 40; i++) {
        const so = await getScriptOutline(storyId);
        if (!so.pending) {
          setScriptOutline(so.outline as unknown as WizardScriptOutline);
          setProgress(100);
          setAdjust('');
          // 组件可能已被关闭（卸载）：直接落盘，保证后台跑完后重开可见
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
      setGenerating(false);
    }
  };

  const genOutline = async (adjustText: string) => {
    setGenerating(true);
    setGenError(null);
    jobIdRef.current = null;
    setJobId(null);
    // 取消可能仍在后台跑的旧流（用户重开后又点生成时），避免双流互覆
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      // 市场拆解参考只在生成时注入（不污染表单与草稿）：吸收爽感骨架、避开拆解指出的坑
      const promptText = marketContext
        ? `${prompt}\n\n【市场扫榜拆解参考——请吸收其结构方法论，但设定必须原创】${marketContext}`
        : prompt;
      for await (const ev of genOutlineStream({
        prompt: promptText,
        genre,
        audience,
        length,
        style,
        protagonist,
        opening: '',
        title: bookTitle,
        viewpoint,
        word_count: wordCount,
        adjust: adjustText,
        platform,
        golden_finger: goldenFinger,
        reference_work: referenceWork,
        total_chapters: totalChapters,
        signal: ctrl.signal,
      })) {
        if (ev.event === 'job') {
          const id = Number(ev.data);
          if (Number.isSafeInteger(id) && id > 0) {
            jobIdRef.current = id;
            setJobId(id);
            // 收到服务端 ID 当场落盘：若用户此刻关闭弹窗，不能等 React 的 effect
            // 下一帧才记住它，否则重开后无法查询精确任务状态。
            localStorage.setItem(DRAFT_KEY, JSON.stringify({
              prompt, genre, audience, length, platform, style, viewpoint, wordCount,
              protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
              scriptDuration, scriptEpisodes, scriptStoryId,
              generating: true, chars: acc.length, jobId: id,
            }));
          }
        } else if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
          setOutlineChars(acc.length);
          // 真实信号：首token后停在 10%（无真实总量不瞎涨），解析/落盘再跳
          setProgress((prev) => Math.max(prev, 10));
          // 弹窗已关闭/卸载时，把活进度节流落盘——重开的弹窗轮询草稿就能
          // 显示实时字数、跑完自动出结果（挂载期间草稿 effect 已在写，无需重复）
          if (detachedRef.current) {
            const now = Date.now();
            if (now - lastLiveRef.current > 800) {
              lastLiveRef.current = now;
              localStorage.setItem(DRAFT_KEY, JSON.stringify({
                prompt, genre, audience, length, platform, style, viewpoint, wordCount,
                protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
                scriptDuration, scriptEpisodes, scriptStoryId,
                generating: true, chars: acc.length, jobId: jobIdRef.current,
              }));
            }
          }
        } else if (ev.event === 'error') {
          // 上游错误（如内容审核拦截/欠费）解析为用户可读消息透出
          throw new Error(parseSseError(ev.data));
        }
      }
      // 模型偶发非法转义/截断会让严格 JSON.parse 失败逼用户重摇（重新花钱），
      // 这里走容错提取：围栏/说明文字/截断/坏转义都能兜住
      const data = extractJsonLoose(acc) as WizardOutline;
      setProgress(95);
      setOutline(data);
      setProgress(100);
      setAdjust('');
      // 组件可能已被关闭（卸载）：保存草稿的 effect 不会再触发，
      // 这里直接落盘，保证后台跑完后重开弹窗能自动恢复结果。
      localStorage.setItem(DRAFT_KEY, JSON.stringify({
        prompt, genre, audience, length, platform, style, viewpoint, wordCount,
        protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
        scriptDuration, scriptEpisodes, scriptStoryId,
        outline: data, scriptOutline,
      }));
      // 云端存档(历史建书)：一句话规划留档，控制台可恢复；确认建书后标记 created
      try {
        const saved = await saveStoryDraft({
          kind: 'gen_wizard',
          title: data.title || prompt.slice(0, 12),
          payload: {
            outline: data,
            prompt, genre, audience, length, platform, style, viewpoint, wordCount,
            protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
          },
        });
        lsSetString(LS_KEYS.genWizardDraftId, String(saved.id));
      } catch { /* 存档失败不阻塞 */ }
      // 后台跑完了：通知用户（toast 为全局，组件卸载后也能弹）。
      // 弹窗开着（作者正看着接活的进度页）时不再提示「重新打开」——
      // 结果已经自动出现在眼前，这句话自相矛盾
      if (detachedRef.current) {
        toast.success('《' + (data.title || '全书规划') + '》已生成完成，重新打开向导即可查看');
      }
      // 创作材料：大纲出稿即后台预生成（DNA+节拍表），确认时随 apply-outline 提交，
      // 服务端不再重复生成；失败/过短时确认传 null 由服务端兜底。
      // 旧弹窗已卸载时，由重开后的实例负责预生成材料；否则两份实例
      // 会为同一份规划各发一次付费请求。
      if (!detachedRef.current) startMaterials(data);
    } catch (err) {
      if ((err as Error)?.name !== 'AbortError') {
        // 内联常驻错误卡（含真实上游原因）+ toast 双通道，用户不再只见「解析失败」
        const msg = (err as Error)?.message || '生成失败，请稍后重试';
        setGenError(msg);
        toast.error('概要生成失败', { description: msg });
        // 关闭状态下失败的：把「还在跑」标记摘掉，否则重开的弹窗会一直等一个
        // 已经死掉的流（轮询 20s 才超时回落，白等）
        if (detachedRef.current) {
          localStorage.setItem(DRAFT_KEY, JSON.stringify({
            prompt, genre, audience, length, platform, style, viewpoint, wordCount,
            protagonist, bookTitle, goldenFinger, referenceWork, totalChapters,
            scriptDuration, scriptEpisodes, scriptStoryId,
            generating: false,
          }));
        }
      }
    } finally {
      setGenerating(false);
    }
  };

  const onNext = () => {
    if (!ready) return;
    if (isScript) void genScriptOutline();
    else void genOutline('');
  };

  // ── 创作材料预生成：大纲出稿即开跑，确认时通常已就绪 ──
  // 失败/过短 → 置 null，确认时交服务端兜底（与旧行为一致），绝不阻断建书。
  const startMaterials = (o: WizardOutline) => {
    if (isScript) return;
    const runId = ++matsRunRef.current;
    setMats(null);
    setMatsStatus('running');
    setMatsLabel('开始生成创作材料');
    void (async () => {
      try {
        let dna = '';
        let beats = '';
        for await (const ev of genMaterialsStream({
          title: o.title || '',
          bible: (o.bible ?? {}) as object,
          outline: o.outline,
        })) {
          if (matsRunRef.current !== runId) return; // 已有更新一次运行（重新生成/卸载）
          if (ev.event === 'progress' && ev.data) {
            try {
              const p = JSON.parse(ev.data) as { label?: string };
              if (p.label) setMatsLabel(p.label);
            } catch { /* 进度解析失败忽略 */ }
          } else if (ev.event === 'done' && ev.data) {
            try {
              const d = JSON.parse(ev.data) as { dna?: string; beats?: string };
              dna = d.dna || '';
              beats = d.beats || '';
            } catch { /* done 解析失败按失败处理 */ }
          } else if (ev.event === 'error') {
            throw new Error(parseSseError(ev.data, '材料生成失败'));
          }
        }
        if (matsRunRef.current !== runId) return;
        // 与服务端兜底同一标准（<100 字视为无效）
        const next = dna.length > 100 && beats.length > 100 ? { dna, beats } : null;
        setMats(next);
        setMatsStatus(next ? 'done' : 'failed');
      } catch {
        if (matsRunRef.current === runId) {
          setMats(null);
          setMatsStatus('failed');
        }
      }
    })();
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

  const tag = (label: string | number, on: boolean, onClick: () => void) => (
    <button key={label} type="button" onClick={onClick} className={`hwz-tag${on ? ' on' : ''}`}>
      {label}
    </button>
  );

  // bible 固化（每章字数 / 平台 / 金手指 / 参考作品）已抽到 lib/plan/bible.ts，
  // 与扫榜建书（MarketFlow）共用同一实现，避免两条建书路径的写作资产漂移。
  // 调用点见下方 onConfirm。

  return (
    <div className="hwz-overlay" onClick={handleClose}>
      <div className="hwz-panel" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="hwz-head">
          <span className="hwz-step">
            {view === 'form' ? '说说你的想法' : '全书规划'}
          </span>
          <span className="t">
            {view === 'form'
              ? '说说你的想法'
              : isScript
                ? (scriptOutline?.source ?? '正在创作短剧…')
                : (outline?.title ?? '正在创作…')}
          </span>
          <button className="hwz-x" onClick={handleClose} aria-label="关闭">
            <X size={15} />
          </button>
        </div>

        <div className="hwz-body">
          {/* ═══ 步骤1：需求表单（单弹窗） ═══ */}
          {view === 'form' && (
            <>
              {genError && (
                /* 失败态：内联常驻错误卡（真实上游原因），可改参数后原地重试 */
                <div className="mb-3 w-full rounded-xl border border-red-200 bg-red-50 px-4 py-3">
                  <div className="text-sm font-semibold text-red-700">全书规划生成失败</div>
                  <div className="mt-1 text-xs leading-relaxed text-red-600">{genError}</div>
                  <button
                    type="button"
                    className="mt-2 text-xs font-medium text-red-700 underline underline-offset-2 hover:text-red-800"
                    onClick={() => { setGenError(null); void genOutline(adjust); }}
                  >
                    重试生成
                  </button>
                </div>
              )}
              {marketContext && (
                <div className="hwz-draftbar" role="status">
                  <span>已注入市场扫榜拆解参考：爽感骨架与避坑结论会影响全书规划（可在下方改需求）</span>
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
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  autoFocus
                  placeholder="例：深夜电台主播每晚都会接到一个来自十年前的听众来电…"
                  className="hwz-ta"
                />
              </div>

              {/* 作品类型优先：决定下面的选项结构（默认长篇，非必填） */}
              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">作品类型</span>
                  {LENGTHS.map((l) =>
                    tag(l, length === l, () => {
                      // 必填单选：再点已选中的那个 = 保持选中（不再取消）。
                      // 这几项都是必填单选，取消只会让主按钮变灰 —— 而按钮此前不给原因，
                      // 作者点掉默认项后完全不知道自己点坏了什么（2026-09-22 实测卡三次）。
                      if (length === l) return;
                      setLength(l);
                      setPlatform('');
                    }),
                  )}
                  <span className="hwz-note" style={{ marginLeft: 8 }}>
                    {isScript ? '短剧赛道：平台/时长/集数按短剧规则' : '小说赛道：卷章/字数为小说规则'}
                  </span>
                </div>
              </div>

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">平台/赛道*</span>
                  {(isScript ? SCRIPT_PLATFORMS : PLATFORMS).map((p) => tag(p, platform === p, () => setPlatform(p)))}
                </div>
              </div>

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">题材*</span>
                  {GENRES.map((g) => tag(g, genre === g, () => setGenre(g)))}
                  {tag(customGenreVal || '自定义…', genre === customGenreVal && customGenreVal !== '', () =>
                    customGenreVal ? setGenre('') : setCustomGenreOpen(true),
                  )}
                </div>
              </div>
              {customGenreOpen && (
                <div className="hwz-row" style={{ marginTop: -6 }}>
                  <div className="hwz-group">
                    <input
                      autoFocus
                      value={customGenreVal}
                      onChange={(e) => {
                        setCustomGenreVal(e.target.value);
                        if (e.target.value.trim()) setGenre(e.target.value.trim());
                      }}
                      onBlur={() => setCustomGenreOpen(false)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          setGenre(customGenreVal.trim());
                          setCustomGenreOpen(false);
                        }
                      }}
                      placeholder="输入其他题材，如：灵异 / 宫廷 / 无限流…"
                      className="hwz-input w-56 h-8 text-xs"
                    />
                  </div>
                </div>
              )}

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">读者*</span>
                  {AUDIENCES.map((a) => tag(a, audience === a, () => setAudience(a)))}
                </div>
              </div>

              {/* 高级选项（折叠） */}
              <div className="rounded-lg border border-stone-200/80 bg-white">
                <button
                  type="button"
                  onClick={() => setAdvancedOpen((v) => !v)}
                  className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-xs font-medium text-stone-500 transition hover:text-stone-800"
                >
                  {advancedOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  高级选项（更多设定，全部可选）
                </button>
                {advancedOpen && (
                  <div className="space-y-4 border-t border-stone-100 px-3 py-3">
                    {/* 分组一：故事设定 */}
                    <div>
                      <div className="hwz-label" style={{ fontSize: 11, color: 'var(--c-text-mute, #a49d8c)', marginBottom: 8 }}>
                        故事设定（可选）
                      </div>
                      <div className="space-y-3">
                    <div className="hwz-grid2">
                      <div>
                        <div className="hwz-label">金手指（商业网文建议填）</div>
                        <input
                          value={goldenFinger}
                          onChange={(e) => setGoldenFinger(e.target.value)}
                          placeholder="如：能看见万物寿命，但每次使用自己老一岁"
                          className="hwz-input"
                        />
                      </div>
                      <div>
                        <div className="hwz-label">参考作品（写法参照）</div>
                        <input
                          value={referenceWork}
                          onChange={(e) => setReferenceWork(e.target.value)}
                          placeholder="如：像《十日终焉》的规则流悬疑"
                          className="hwz-input"
                        />
                      </div>
                    </div>
                    <div className="hwz-grid2">
                      <div>
                        <div className="hwz-label">主角（可选）</div>
                        <input
                          value={protagonist}
                          onChange={(e) => setProtagonist(e.target.value)}
                          placeholder="如：23岁落魄青年，负债缠身，却藏着过人的本事"
                          className="hwz-input"
                        />
                      </div>
                      <div>
                        <div className="hwz-label">书名（可选）</div>
                        <input
                          value={bookTitle}
                          onChange={(e) => setBookTitle(e.target.value)}
                          placeholder="如：退婚之后：三年之约"
                          className="hwz-input"
                        />
                      </div>
                    </div>
                      </div>
                    </div>

                    {/* 分组二：写作偏好 */}
                    <div>
                      <div className="hwz-label" style={{ fontSize: 11, color: 'var(--c-text-mute, #a49d8c)', marginBottom: 8 }}>
                        写作偏好（可后改）
                      </div>
                      <div className="space-y-3">
                    <div className="hwz-row">
                      <div className="hwz-group">
                        <span className="gl">文风</span>
                        {STYLES.map((s) => tag(s, style === s, () => setStyle(style === s ? '' : s)))}
                      </div>
                      <div className="hwz-group">
                        <span className="gl">视角</span>
                        {VIEWPOINTS.map((v) => tag(v, viewpoint === v, () => setViewpoint(viewpoint === v ? '' : v)))}
                      </div>
                    </div>
                    <div className="hwz-row">
                      {isScript ? (
                        <>
                          <div className="hwz-group">
                            <span className="gl">单集时长</span>
                            {SCRIPT_DURATIONS.map((d) => tag(`${d}分钟`, scriptDuration === d, () => setScriptDuration(d)))}
                          </div>
                          <div className="hwz-group">
                            <span className="gl">总集数</span>
                            {SCRIPT_EPISODE_COUNTS.map((n) => tag(`${n}集`, scriptEpisodes === n, () => setScriptEpisodes(n)))}
                          </div>
                        </>
                      ) : (
                        <>
                          <div className="hwz-group">
                            <span className="gl">每章字数</span>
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
                          {length === '长篇' && (
                            <div className="hwz-group">
                              <span className="gl">总章数（可选）</span>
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
                      </div>
                    </div>
                  </div>
                )}
              </div>
              <div className="hwz-note">填得越具体，AI 写得越准。只填一句话也能跑。</div>
            </>
          )}

          {/* ═══ 结果页：三区块（概要 / 人物与设定 / 卷章大纲）═ ═ */}
          {view === 'result' && (
            <>
              {isScript ? (
                !scriptOutline ? (
                  <ProgressBlock
                    title="AI 正在生成你的短剧骨架"
                    hint={`已生成 ${scriptChars.toLocaleString()} 字 · 进度按已完成的五件套组件计算（约 2-8 分钟）`}
                    progress={progress}
                    onAbort={() => {
                      abortRef.current?.abort();
                      setGenerating(false);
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
                                  <p className="text-[10px] text-stone-400">场景 {e.sceneIds?.join('、')} · 角色 {e.characterIds?.join('、')}</p>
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
                  // 重开接活：后台流还在跑，实时字数来自轮询草稿；跑完自动切换到结果
                  <div className="flex flex-col items-center justify-center py-16 text-center">
                    <div className="flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-4 py-1.5 text-xs font-medium text-emerald-700">
                      <span className="relative flex h-2 w-2">
                        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                        <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
                      </span>
                      后台仍在生成
                    </div>
                    <div className="font-display mt-5 text-3xl font-semibold tabular-nums text-stone-800">
                      {bgChars.toLocaleString()}
                      <span className="ml-1 text-sm font-normal text-stone-400">字</span>
                    </div>
                    <p className="mt-3 text-xs text-stone-400">关闭弹窗后继续生成 · 请保持网页打开</p>
                    <button type="button" className="hv2-ghost mt-6" onClick={handleClose}>
                      再转入后台
                    </button>
                  </div>
                ) : (
                  <PlanProgress
                    chars={outlineChars}
                    parsed={progress >= 95}
                    onBackground={handleClose}
                    onCancel={() => {
                      abortRef.current?.abort();
                      setGenerating(false);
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
                      <div className="text-sm font-semibold text-red-700">全书规划生成失败</div>
                      <div className="mt-1 text-xs leading-relaxed text-red-600">{genError}</div>
                      <button
                        type="button"
                        className="mt-2 text-xs font-medium text-red-700 underline underline-offset-2 hover:text-red-800"
                        onClick={() => { setGenError(null); void genOutline(adjust); }}
                      >
                        重试生成
                      </button>
                    </div>
                  )}
                  <PlanResultView
                    outline={outline}
                    meta={{ length, genre, audience, viewpoint, platform, wordsPerChapter: wordCount }}
                  />
                  {/* 想调整再摇一次：onAdjust 一直在，短剧路径有 UI、小说路径此前没挂 */}
                  <div className="hwz-tweak">
                    <span className="lab">想调整再摇一次？</span>
                    <input
                      value={adjust}
                      onChange={(e) => setAdjust(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') onAdjust();
                      }}
                      placeholder="比如：女主戏份再重一点 / 前三章直接进主线…"
                      className="hwz-input"
                    />
                    <span className="cost">消耗一次生成</span>
                    <button className="hv2-ghost" onClick={onAdjust} disabled={!adjust.trim() || generating}>
                      {generating ? <Loader2 size={13} className="animate-spin" /> : '带着调整重新生成'}
                    </button>
                  </div>
                </>
              )}
            </>
          )}
        </div>

        {/* 底部：预生成状态靠左、主按钮靠右，同一行。
            状态条原先挂在 footer 外面、落在按钮下方，读起来像「必须先等它跑完才能点」，
            且吃不到内边距、压在面板圆角上——按钮其实一直可点，是位置把便利说成了门槛。 */}
        <div className="hwz-foot">
          {view === 'result' && !isScript && outline && (
            <span className="hwz-foot-stat">
              {creating ? (
                <>
                  <Loader2 size={13} className="animate-spin" />
                  <span className="txt">正在创建作品{mats ? '…' : '，并补齐创作材料…'}</span>
                </>
              ) : matsStatus === 'running' ? (
                <>
                  <Loader2 size={13} className="animate-spin" />
                  <span className="txt">{matsLabel || '正在后台预生成创作材料'}——可以现在就开始，不必等</span>
                </>
              ) : matsStatus === 'done' ? (
                <>
                  <i className="dot" />
                  <span className="txt">创作材料已就绪（角色DNA · 情绪节拍表），将随本次创建一起写入</span>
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
                ? (isScript ? '生成短剧骨架（五件套）' : '生成全书规划（概要+圣经+大纲）')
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
              <Sparkles size={15} /> 没问题，开始写短剧
            </button>
          )}
          {view === 'result' && !isScript && outline && (
            <button
              className="hv2-cta hwz-cta"
              disabled={creating}
              onClick={() => {
                // 建书要等后端（材料未就绪时还要补齐），按钮自己承载等待：
                // 此前弹窗立刻关闭、只剩一个 toast，用户等到最后也不知道发生了什么。
                setCreating(true);
                clearDraft();
                // 材料就绪则随确认提交（服务端跳过重复生成）；未就绪/失败传空串由服务端兜底。
                // 建书失败时后端会保留弹窗，这里把等待态收回，用户可以原地再点一次。
                void Promise.resolve(
                  onConfirm(
                    finalizeBible(outline, {
                      wordsPerChapter: wordCount,
                      totalChapters: length === '长篇' ? totalChapters : 0,
                      platform,
                      goldenFinger,
                      referenceWork,
                    }),
                    mats,
                    undefined,
                    undefined,
                    { genre, audience, length, prompt },
                  ),
                ).finally(() => setCreating(false));
              }}
            >
              {creating ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />}
              {creating ? '正在创建作品…' : '没问题，开始写正文'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
