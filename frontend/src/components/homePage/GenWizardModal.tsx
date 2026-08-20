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
import { renderMd } from './mdRender';
import '../home/v2/home-v2.css';

const STYLES = ['热血爽文', '细腻文艺', '冷峻克制', '轻松幽默', '古风雅致', '悬疑惊悚'];
const VIEWPOINTS = ['第一人称', '第三人称'];
const WORD_COUNTS = [1500, 2000, 3000];
const GENRES = ['玄幻', '都市', '言情', '悬疑', '科幻', '仙侠', '历史', '游戏'];
const AUDIENCES = ['男频', '女频', '全频'];
const LENGTHS = ['短篇', '长篇'];
const PLATFORMS = ['番茄', '七猫', '起点', '掌阅', '纯文学'];

export interface WizardBible {
  platform?: string;
  word_count?: number;
  protagonist?: {
    name?: string;
    personality?: string;
    motivation?: string;
    starting_state?: string;
    arc?: string;
    fear?: string;
    desire?: string;
    drive?: string;
    speech?: string;
    mannerism?: string;
    senses?: string;
  };
  core_conflict?: string;
  world_rules?: string[];
  supporting_cast?: { name?: string; role?: string; function?: string; contempt?: string }[];
  emotion_agents?: { name?: string; feedback?: string; habit?: string }[];
  foreshadowing_plan?: {
    seed?: string;
    setup_chapter?: number;
    payoff?: string;
    payoff_chapter?: number;
  }[];
}

export interface WizardOutline {
  title: string;
  style_note: string;
  premise: string;
  bible?: WizardBible;
  outline: { volume: string; chapters: { name: string; summary: string }[] }[];
}

interface Props {
  open: boolean;
  initialPrompt?: string;
  genre: string;
  audience: string;
  length: string;
  onClose: () => void;
  onConfirm: (outline: WizardOutline, materials: { dna: string; beats: string } | null) => void;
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

  const ready = !!prompt.trim() && !!platform && !!genre && !!audience && !!length;

  // ── 结果：概要+圣经+大纲 ──
  const [outline, setOutline] = useState<WizardOutline | null>(null);
  const [adjust, setAdjust] = useState('');
  const [generating, setGenerating] = useState(false);
  const [expandedVol, setExpandedVol] = useState<Set<number>>(new Set());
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
  const view = outline || generating ? 'result' : 'form';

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
    void genOutline('');
  };

  const onAdjust = () => {
    if (!adjust.trim()) return;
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
            {view === 'form' ? '说说你的想法' : outline?.title ?? '正在创作…'}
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

              <div className="hwz-row">
                <div className="hwz-group">
                  <span className="gl">平台/赛道*</span>
                  {PLATFORMS.map((p) => tag(p, platform === p, () => setPlatform(platform === p ? '' : p)))}
                  <span className="hwz-note" style={{ marginLeft: 8 }}>决定结构与节奏规则</span>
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
                <div className="hwz-group">
                  <span className="gl">篇幅*</span>
                  {LENGTHS.map((l) => tag(l, length === l, () => setLength(length === l ? '' : l)))}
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
              {/* Tab 栏 */}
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

              {/* Tab 1：规划（生成中转圈，完成即填充） */}
              {resultTab === 'plan' && (
                <>
              {!outline ? (
                <div className="flex flex-col items-center justify-center py-20 text-center">
                  <Loader2 size={28} className="mb-4 animate-spin text-emerald-500" />
                  <div className="font-display text-base font-bold text-stone-800">
                    AI 正在创作你的全书规划
                  </div>
                  <p className="mt-2 text-xs text-stone-400">
                    概要、故事圣经、大纲生成中，完成后自动接着生成创作材料（首次约 1-3 分钟）
                  </p>
                  <div className="mt-6 w-full max-w-sm">
                    <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500 transition-all duration-700"
                        style={{ width: `${Math.min(shownProgress, 100)}%` }}
                      />
                    </div>
                    <div className="mt-1.5 text-[11px] font-medium text-stone-400">
                      正在构思中… {Math.round(shownProgress)}%
                    </div>
                  </div>
                  <button
                    type="button"
                    className="hv2-ghost mt-6"
                    onClick={() => {
                      abortRef.current?.abort();
                      setGenerating(false);
                    }}
                  >
                    返回修改需求
                  </button>
                </div>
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

              {/* Tab 2：创作材料（DNA + 节拍表，单独一页） */}
              {resultTab === 'mats' && (
                <div ref={matsRef}>
                  {genMats && !materials && (
                    <div className="flex flex-col items-center justify-center py-20 text-center">
                      <Loader2 size={24} className="mb-3 animate-spin text-emerald-500" />
                      <div className="text-xs text-stone-400">正在生成创作材料（角色DNA + 节拍表）…</div>
                      <div className="mt-5 w-full max-w-sm">
                        <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-emerald-500 transition-all duration-700"
                            style={{ width: `${Math.min(shownProgress, 100)}%` }}
                          />
                        </div>
                        <div className="mt-1.5 text-[11px] font-medium text-stone-400">
                          {Math.round(shownProgress)}%
                        </div>
                      </div>
                    </div>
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
              生成全书规划（概要+圣经+大纲）
            </button>
          )}
          {view === 'result' && outline && (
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
