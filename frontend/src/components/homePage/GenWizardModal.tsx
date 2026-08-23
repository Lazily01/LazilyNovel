/**
 * AI 写作向导弹窗（步骤切换 + 大结果页）：
 * - 步骤1：单弹窗，只说需求（表单）
 * - 点击生成 → 生成中视图（实时进度）
 * - 生成完 → 结果页（大弹窗）：② 概要+故事圣经+大纲（左右分栏）→ ③ DNA+节拍表（左右分栏）
 */
import { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { genMaterialsStream, genOutlineStream } from '../../lib/api/chapters';
import { createScript, getScriptOutline, streamScriptOutline } from '../../lib/api/scriptWriting';
import { renderMd } from '../../lib/mdRender';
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
import { ProgressBlock } from './genWizard/ProgressBlock';
import type { WizardBible, WizardOutline } from './genWizard/types';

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

interface Props {
  open: boolean;
  initialPrompt?: string;
  genre: string;
  audience: string;
  length: string;
  onClose: () => void;
  /** 小说：outline+materials；短剧：scriptOutline+scriptStoryId（第三个/第四个参数） */
  onConfirm: (
    outline: WizardOutline,
    materials: { dna: string; beats: string } | null,
    scriptOutline?: WizardScriptOutline,
    scriptStoryId?: number,
  ) => void;
}

export function GenWizardModal({
  open,
  initialPrompt = '',
  genre: initialGenre,
  audience: initialAudience,
  length: initialLength,
  onClose,
  onConfirm,
}: Props) {
  // ── 步骤1：需求表单 ──
  const [prompt, setPrompt] = useState(initialPrompt);
  const [genre, setGenre] = useState(initialGenre);
  const [audience, setAudience] = useState(initialAudience);
  const [length, setLength] = useState(initialLength);
  const [protagonist, setProtagonist] = useState('');
  const [bookTitle, setBookTitle] = useState('');
  const [style, setStyle] = useState('');
  const [viewpoint, setViewpoint] = useState('');
  const [wordCount, setWordCount] = useState(0);
  const [platform, setPlatform] = useState('');
  const [goldenFinger, setGoldenFinger] = useState('');
  const [referenceWork, setReferenceWork] = useState('');
  const [totalChapters, setTotalChapters] = useState(0);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const isScript = length === '短剧';
  // 短剧专属：单集时长（分钟）/ 总集数
  const [scriptDuration, setScriptDuration] = useState(3);
  const [scriptEpisodes, setScriptEpisodes] = useState(60);
  // 短剧：作品先秒建（骨架挂在作品下），生成后预览确认
  const [scriptStoryId, setScriptStoryId] = useState<number | null>(null);
  const [scriptOutline, setScriptOutline] = useState<WizardScriptOutline | null>(null);
  const [scriptGates, setScriptGates] = useState<{ name: string; ok: boolean; detail: string }[]>([]);
  // 生成中已输出字符数（进度封顶时展示真实进展）
  const [scriptChars, setScriptChars] = useState(0);

  const ready = !!prompt.trim() && !!platform && !!genre && !!audience && !!length;

  // ── 结果：概要+圣经+大纲 ──
  const [outline, setOutline] = useState<WizardOutline | null>(null);
  const [adjust, setAdjust] = useState('');
  const [generating, setGenerating] = useState(false);
  const [expandedVol, setExpandedVol] = useState<Set<number>>(new Set());
  // 短剧分集梗概折叠
  const [expandedEp, setExpandedEp] = useState<Set<number>>(new Set());
  const abortRef = useRef<AbortController | null>(null);

  // ── 结果：创作材料 ──
  const [materials, setMaterials] = useState<{ dna: string; beats: string } | null>(null);
  const [genMats, setGenMats] = useState(false);
  // 结果页 Tab：规划（②）｜创作材料（③）
  const [resultTab, setResultTab] = useState<'plan' | 'mats'>('plan');

  // 生成进度：真实信号（概要按字数推进 / 材料按完成份数推进）
  const [progress, setProgress] = useState(0);
  // 首token前的地板进度（缓慢爬到25%，避免卡在0%）
  const [floor, setFloor] = useState(0);
  useEffect(() => {
    if (!generating) {
      setFloor(0);
      return;
    }
    setFloor(2);
    const timer = setInterval(() => setFloor((f) => Math.min(25, f + 2)), 1200);
    return () => clearInterval(timer);
  }, [generating]);
  const shownProgress = Math.max(progress, floor);

  // 自动滚动：材料出来滚到材料区（Tab 视图下不再需要，保留空实现）
  const matsRef = useRef<HTMLDivElement | null>(null);

  if (!open) return null;

  // 视图：点击生成后立刻进入结果页（转圈在结果页内，完成即填充）
  const view = outline || scriptOutline || generating ? 'result' : 'form';

  // ── 短剧：秒建作品 → 流式生成骨架五件套 → 填充预览 ──
  const genScriptOutline = async () => {
    setGenerating(true);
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
      let deltaCount = 0;
      for await (const ev of streamScriptOutline(storyId, ctrl.signal)) {
        if (ev.event === 'delta' && ev.data) {
          acc += String(ev.data);
          // 阶段驱动进度：生成期缓慢涨到 75% 封顶（不猜总量，避免早触顶假卡）
          deltaCount++;
          setScriptChars(acc.length);
          setProgress(Math.min(75, 10 + deltaCount / 8));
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
          return;
        }
        await new Promise((r) => setTimeout(r, 3000));
      }
      throw new Error('骨架生成较慢（60 集约 3-8 分钟），请稍后再试');
    } catch (err) {
      toast.error('短剧骨架生成失败', {
        description: err instanceof Error ? err.message : '请重试',
      });
    } finally {
      setGenerating(false);
    }
  };

  const genOutline = async (adjustText: string) => {
    setGenerating(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      let acc = '';
      for await (const ev of genOutlineStream({
        prompt,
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
        if (ev.event === 'delta' && ev.data) {
          acc += ev.data;
          // 真实进度：按已生成字数推进（预计约3200字，封顶95%等解析）
          setProgress(Math.min(95, acc.length / 32));
        }
      }
      const start = acc.indexOf('{');
      const end = acc.lastIndexOf('}');
      if (start === -1 || end <= start) throw new Error('概要解析失败');
      const data = JSON.parse(acc.slice(start, end + 1)) as WizardOutline;
      setOutline(data);
      setProgress(100);
      setMaterials(null);  // 概要变了，旧创作材料作废
      setResultTab('plan');
      setExpandedVol(new Set([0]));
      setAdjust('');
      // 自动接着生成创作材料（DNA+节拍表）
      await onGenMaterials(data);
    } catch {
      toast.error('概要生成失败，请重试');
    } finally {
      setGenerating(false);
    }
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

  const onGenMaterials = async (o: WizardOutline) => {
    if (genMats) return;
    setGenMats(true);
    setProgress(0);
    setFloor(0);
    try {
      let dna = '';
      let beats = '';
      for await (const ev of genMaterialsStream({
        title: o.title,
        bible: o.bible ?? {},
        outline: o.outline,
      })) {
        if (ev.event === 'progress') {
          try {
            const p = JSON.parse(ev.data) as { done: number; total: number; label: string };
            // 真实进度：每完成一份材料推进一段（0/2=10% → 1/2=55% → 2/2=95%）
            setProgress(10 + (p.done / Math.max(p.total, 1)) * 85);
          } catch {
            // 忽略解析失败
          }
        } else if (ev.event === 'done') {
          try {
            const d = JSON.parse(ev.data) as { dna: string; beats: string };
            dna = d.dna;
            beats = d.beats;
          } catch {
            // 忽略
          }
        }
      }
      setProgress(100);
      if (!dna && !beats) {
        // 两端都为空 = 生成失败（如请求被中断），不落空材料
        throw new Error('材料为空');
      }
      setMaterials({ dna, beats });
      setResultTab('mats');
    } catch {
      toast.error('创作材料生成失败，可点按钮重试');
    } finally {
      setGenMats(false);
    }
  };

  const tag = (label: string | number, on: boolean, onClick: () => void) => (
    <button type="button" onClick={onClick} className={`hwz-tag${on ? ' on' : ''}`}>
      {label}
    </button>
  );

  // 每章字数固化进圣经（写引擎按此目标±200执行，机械检查按此验收）
  const finalizeWordCount = (o: WizardOutline): WizardOutline =>
    wordCount > 0 ? { ...o, bible: { ...(o.bible ?? {}), word_count: wordCount } } : o;

  return (
    <div className="hwz-overlay" onClick={onClose}>
      <div className="hwz-panel" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="hwz-head">
          <span className="hwz-step">
            {view === 'form' ? '第一步 · 说需求' : '第二步 · 全书规划'}
          </span>
          <span className="t">
            {view === 'form'
              ? '说说你的想法'
              : isScript
                ? (scriptOutline?.source ?? '正在创作短剧…')
                : (outline?.title ?? '正在创作…')}
          </span>
          <button className="hwz-x" onClick={onClose} aria-label="关闭">
            <X size={15} />
          </button>
        </div>

        <div className="hwz-body">
          {/* ═══ 步骤1：需求表单（单弹窗） ═══ */}
          {view === 'form' && (
            <>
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

              {/* 作品类型优先：决定下面的选项结构 */}
              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">作品类型*</span>
                  {LENGTHS.map((l) =>
                    tag(l, length === l, () => {
                      setLength(length === l ? '' : l);
                      if (length !== l) setPlatform('');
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
                  {(isScript ? SCRIPT_PLATFORMS : PLATFORMS).map((p) => tag(p, platform === p, () => setPlatform(platform === p ? '' : p)))}
                </div>
              </div>

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">题材*</span>
                  {GENRES.map((g) => tag(g, genre === g, () => setGenre(genre === g ? '' : g)))}
                </div>
                <div className="hwz-group">
                  <span className="gl">读者*</span>
                  {AUDIENCES.map((a) => tag(a, audience === a, () => setAudience(audience === a ? '' : a)))}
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
                  高级选项（金手指 / 参考作品 / 人设 / 字数，可选）
                </button>
                {advancedOpen && (
                  <div className="space-y-3 border-t border-stone-100 px-3 py-3">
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
                )}
              </div>
              <div className="hwz-note">填得越具体，AI 写得越准。只填一句话也能跑。</div>
            </>
          )}

          {/* ═══ 结果页：点击后立刻进入，转圈在页内，完成即填充 ═══ */}
          {view === 'result' && (
            <>
              {/* Tab 栏（短剧只有规划，无创作材料 Tab） */}
              {!isScript && (
              <div className="flex items-center gap-1 rounded-xl border border-stone-200 bg-stone-50 p-1">
                <button
                  type="button"
                  onClick={() => setResultTab('plan')}
                  className={`flex-1 rounded-lg px-3 py-2 text-xs font-semibold transition-all ${
                    resultTab === 'plan'
                      ? 'bg-white text-stone-800 shadow-sm'
                      : 'text-stone-400 hover:text-stone-600'
                  }`}
                >
                  ② 规划 · 概要 + 故事圣经 + 大纲
                </button>
                <button
                  type="button"
                  onClick={() => setResultTab('mats')}
                  className={`flex-1 rounded-lg px-3 py-2 text-xs font-semibold transition-all ${
                    resultTab === 'mats'
                      ? 'bg-white text-stone-800 shadow-sm'
                      : 'text-stone-400 hover:text-stone-600'
                  }`}
                >
                  ③ 创作材料 · DNA + 节拍表
                  {genMats && !materials && (
                    <Loader2 size={11} className="ml-1.5 inline animate-spin text-emerald-500" />
                  )}
                  {materials && !genMats && (
                    <span className="ml-1.5 inline-block h-1.5 w-1.5 rounded-full bg-emerald-500 align-middle" />
                  )}
                </button>
              </div>
              )}

              {/* Tab 1：规划（生成中转圈，完成即填充） */}
              {resultTab === 'plan' && (
                <>
              {isScript ? (
                !scriptOutline ? (
                  <ProgressBlock
                    title="AI 正在生成你的短剧骨架"
                    hint={`已生成 ${scriptChars.toLocaleString()} 字 · 人物表 / 场景表 / 爽点表 / 分集梗概生成中（约 2-8 分钟）`}
                    progress={shownProgress}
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
              ) : (
                <>
              {!outline ? (
                <ProgressBlock
                  title="AI 正在创作你的全书规划"
                  hint="概要、故事圣经、大纲生成中，完成后自动接着生成创作材料（首次约 1-3 分钟）"
                  progress={shownProgress}
                  onAbort={() => {
                    abortRef.current?.abort();
                    setGenerating(false);
                  }}
                />
              ) : (
              <div className="hwz-two-col">
                {/* 左：概要 + 故事圣经 */}
                <div className="hwz-col">
                  <h3 className="hwz-title">{outline.title}</h3>
                  <p className="hwz-stylenote">文风：{outline.style_note || '未指定'}</p>
                  <div className="hwz-premise">
                    <div className="pl">开篇概要</div>
                    <p>{outline.premise}</p>
                  </div>
                  {outline.bible && (
                    <div className="mt-3">
                      <div className="hwz-sec">故事设定（全书地基）</div>
                      <div className="hwz-cards">
                        {outline.bible.protagonist?.name && (
                          <div className="hwz-card">
                            <div className="cl">主角 · {outline.bible.protagonist.name}</div>
                            {outline.bible.protagonist.personality && <p>性格：{outline.bible.protagonist.personality}</p>}
                            {outline.bible.protagonist.motivation && <p>动机：{outline.bible.protagonist.motivation}</p>}
                            {outline.bible.protagonist.starting_state && <p>开篇处境：{outline.bible.protagonist.starting_state}</p>}
                            {outline.bible.protagonist.arc && <p>成长弧线：{outline.bible.protagonist.arc}</p>}
                            {outline.bible.protagonist.fear && <p>核心恐惧：{outline.bible.protagonist.fear}</p>}
                            {outline.bible.protagonist.desire && <p>内心渴望：{outline.bible.protagonist.desire}</p>}
                            {outline.bible.protagonist.drive && <p>行为驱动：{outline.bible.protagonist.drive}</p>}
                            {outline.bible.protagonist.speech && <p>说话节奏：{outline.bible.protagonist.speech}</p>}
                            {outline.bible.protagonist.mannerism && <p>小动作：{outline.bible.protagonist.mannerism}</p>}
                            {outline.bible.protagonist.senses && <p>感知清单：{outline.bible.protagonist.senses}</p>}
                          </div>
                        )}
                        {outline.bible.core_conflict && (
                          <div className="hwz-card">
                            <div className="cl">核心冲突</div>
                            <p>{outline.bible.core_conflict}</p>
                          </div>
                        )}
                        {(outline.bible.world_rules?.length ?? 0) > 0 && (
                          <div className="hwz-card">
                            <div className="cl">世界观规则</div>
                            <ul>
                              {outline.bible.world_rules!.map((r, i) => (
                                <li key={i}>· {r}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {(outline.bible.supporting_cast?.length ?? 0) > 0 && (
                          <div className="hwz-card">
                            <div className="cl">关键配角</div>
                            <ul>
                              {outline.bible.supporting_cast!.map((c, i) => (
                                <li key={i}>
                                  <b>{c.name}</b>
                                  {c.role && <span>（{c.role}）</span>}
                                  {c.function && <span>{c.function}</span>}
                                  {c.contempt && <span className="hwz-note">轻蔑台词：{c.contempt}</span>}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {(outline.bible.emotion_agents?.length ?? 0) > 0 && (
                          <div className="hwz-card">
                            <div className="cl">情绪代理人</div>
                            <ul>
                              {outline.bible.emotion_agents!.map((a, i) => (
                                <li key={i}>
                                  <b>{a.name}</b>
                                  {a.feedback && <span>（{a.feedback}）</span>}
                                  {a.habit && <span>{a.habit}</span>}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {(outline.bible.foreshadowing_plan?.length ?? 0) > 0 && (
                          <div className="hwz-card">
                            <div className="cl">伏笔计划</div>
                            <ul>
                              {outline.bible.foreshadowing_plan!.map((f, i) => (
                                <li key={i}>
                                  「{f.seed}」第{f.setup_chapter}章埋 → 第{f.payoff_chapter}章回收：{f.payoff}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {/* 右：大纲 */}
                <div className="hwz-col">
                  <div className="hwz-sec">大纲（卷 / 章）</div>
                  <div className="hwz-cards">
                    {outline.outline.map((vol, vi) => {
                      const volOpen = expandedVol.has(vi);
                      return (
                        <div key={vi} className="hwz-vol">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedVol((prev) => {
                                const n = new Set(prev);
                                if (n.has(vi)) n.delete(vi);
                                else n.add(vi);
                                return n;
                              })
                            }
                          >
                            {volOpen ? <ChevronDown size={14} className="text-stone-400" /> : <ChevronRight size={14} className="text-stone-400" />}
                            <span className="vn">{vol.volume}</span>
                            <span className="vc">{vol.chapters.length} 章</span>
                          </button>
                          {volOpen && (
                            <ol>
                              {vol.chapters.map((ch, ci) => (
                                <li key={ci}>
                                  <span className="cn">{ci + 1}</span>
                                  <span className="ct">
                                    <b>{ch.name}</b>
                                    {ch.summary}
                                  </span>
                                </li>
                              ))}
                            </ol>
                          )}
                        </div>
                      );
                    })}
                  </div>
                  <div className="hwz-adjust mt-3">
                    <input
                      value={adjust}
                      onChange={(e) => setAdjust(e.target.value)}
                      placeholder="想调整的地方，如：主角换成女的，开头改成雨夜退婚"
                      className="hwz-input"
                    />
                    <button className="hv2-ghost" onClick={onAdjust} disabled={!adjust.trim() || generating}>
                      {generating ? <Loader2 size={13} className="animate-spin" /> : '重新生成概要'}
                    </button>
                  </div>
                </div>
              </div>
              )}
                </>
              )}
                </>
              )}

              {/* Tab 2：创作材料（DNA + 节拍表，单独一页） */}
              {resultTab === 'mats' && (
                <div ref={matsRef}>
                  {genMats && !materials && (
                    <ProgressBlock
                      title=""
                      hint="正在生成创作材料（角色DNA + 节拍表）…"
                      progress={shownProgress}
                    />
                  )}
                  {materials && (
                    <div className="hwz-two-col">
                      <div className="hwz-col">
                        <div className="hwz-sec">角色DNA档案</div>
                        <div
                          className="hwz-doc md"
                          dangerouslySetInnerHTML={{ __html: renderMd(materials.dna) }}
                        />
                      </div>
                      <div className="hwz-col">
                        <div className="hwz-sec">情绪节拍表</div>
                        <div
                          className="hwz-doc md"
                          dangerouslySetInnerHTML={{ __html: renderMd(materials.beats) }}
                        />
                      </div>
                    </div>
                  )}
                  {materials && (
                    <div className="hwz-adjust mt-3">
                      <button
                        className="hv2-ghost"
                        onClick={() => outline && void onGenMaterials(outline)}
                        disabled={genMats}
                      >
                        {genMats ? <Loader2 size={13} className="animate-spin" /> : '重新生成材料'}
                      </button>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>

        {/* 底部主按钮：按视图切换 */}
        <div className="hwz-foot">
          {view === 'form' && (
            <button className="hv2-cta hwz-cta" onClick={onNext} disabled={!ready}>
              {isScript ? '生成短剧骨架（五件套）' : '生成全书规划（概要+圣经+大纲）'}
            </button>
          )}
          {view === 'result' && isScript && scriptOutline && (
            <button
              className="hv2-cta hwz-cta"
              onClick={() => {
                if (scriptStoryId == null) {
                  toast.error('短剧作品尚未创建');
                  return;
                }
                onConfirm(undefined as unknown as WizardOutline, null, scriptOutline, scriptStoryId);
              }}
            >
              <Sparkles size={15} /> 没问题，开始写短剧
            </button>
          )}
          {view === 'result' && !isScript && outline && (
            !materials ? (
              <button
                className="hv2-cta hwz-cta"
                onClick={() => void onGenMaterials(outline)}
                disabled={genMats}
              >
                {genMats ? (
                  <>
                    <Loader2 size={15} className="animate-spin" /> 正在生成创作材料…
                  </>
                ) : (
                  '生成创作材料（DNA+节拍表）'
                )}
              </button>
            ) : (
              <button
                className="hv2-cta hwz-cta"
                onClick={() => onConfirm(finalizeWordCount(outline), materials)}
              >
                <Sparkles size={15} /> 没问题，开始写正文
              </button>
            )
          )}
        </div>
      </div>
    </div>
  );
}
