import { ChapterPlanCard } from './ChapterPlan';
import type { PlanRequest } from './assistantStore';
/**
 * 创作大纲弹窗（顶栏「大纲」入口）。
 * 结构照抄设计预览 v5：顶部条（modal-bar）+ 左右分栏（side 索引 / content 卡片）。
 * 操作（字数/导入材料/AI生成/卷末回填/世界观）收在底部轻量「设定」。
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  BookMarked, BookOpen, CircleDot, Compass, FileUp, FlaskConical, Gauge, Globe2, ListOrdered, Loader2,
  Map, MessageSquareText, Pencil, RotateCcw, ScrollText, Settings, ShieldCheck, Sparkles, TriangleAlert, Users, X, Zap,
} from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { useAssistantStore } from './assistantStore';
import {
  absorbBlueprint, completeChapters, generateChapterCard, generateChapterStory, getBlueprint, generateBlueprint, parseBlueprintMaterials,
  previewAnchors, saveBlueprint, saveChapterCard, saveChapterStory, upgradeLength,
  type Blueprint, type BlueprintChapter, type ChapterCard, type ChapterState,
} from '../../lib/api/blueprint';
import {
  getChapterWordCount, getStoryBible, updateChapterWordCount,
  type StoryBible,
} from '../../lib/api/stories';
import { ApiError } from '../../lib/api/client';
import './blueprint-modal.css';
import OutlineWorkspace from './OutlineWorkspace';

const WORD_COUNT_PRESETS = [1500, 2000, 2500, 3000, 4000];
const SHORT_MAX_CHARS = 100_000;

interface Props {
  open: boolean;
  storyId: number;
  storyTitle?: string;
  chapterNumber: number | null;
  planStart?: PlanRequest;
  onClose: () => void;
  onOpenWorld: () => void;
  /** 跳转到指定章号（章级时间线点击） */
  onGoChapter?: (chapterNumber: number) => void;
}

const LENGTH_LABEL: Record<string, string> = { long: '长篇', medium: '中篇', short: '短篇', script: '短剧' };
const ROLE_LABEL: Record<string, string> = {
  protagonist: '主角',
  supporting: '配角',
  antagonist: '反派',
  emotion_agent: '情绪代理人',
};

type TabKey = 'story' | 'progress' | 'acts' | 'beats' | 'foreshadowing' | 'premise' | 'rules' | 'characters' | 'ability' | 'forbidden' | 'discipline';

type ImportView = 'ops' | 'form' | 'preview';

const ICONS: Record<TabKey, React.ReactNode> = {
  story: <BookOpen size={14} />,
  progress: <Compass size={14} />,
  acts: <BookMarked size={14} />,
  beats: <CircleDot size={14} />,
  foreshadowing: <Zap size={14} />,
  premise: <ScrollText size={14} />,
  rules: <ShieldCheck size={14} />,
  characters: <Users size={14} />,
  ability: <Gauge size={14} />,
  forbidden: <TriangleAlert size={14} />,
  discipline: <Map size={14} />,
};

const TABS: { key: TabKey; label: string; group: string }[] = [
  { key: 'story', label: '完整故事', group: '规划' },
  { key: 'progress', label: '进度', group: '规划' },
  { key: 'acts', label: '篇纲', group: '规划' },
  { key: 'beats', label: '节拍', group: '规划' },
  { key: 'foreshadowing', label: '伏笔', group: '规划' },
  { key: 'premise', label: '主线', group: '设定' },
  { key: 'rules', label: '规则', group: '设定' },
  { key: 'characters', label: '人物', group: '状态' },
  { key: 'ability', label: '能力', group: '状态' },
  { key: 'forbidden', label: '禁止', group: '约束' },
  { key: 'discipline', label: '纪律', group: '约束' },
];

const IMPORT_FIELDS: [string, string][] = [
  ['总体结构', '规格/主线/规则/二十卷规划/伏笔总账/纪律'],
  ['卷章大纲', '如「第一卷50章大纲」逐章列表'],
  ['情绪节拍表', '章节段/强度/主情绪/价值转折'],
  ['角色档案', '角色DNA（当前状态将提取）'],
  ['进度汇总', '已写章节/当前卷/人物当前状态/伏笔状态'],
];

export default function BlueprintModal({ planStart, open, storyId, storyTitle, chapterNumber, onClose, onOpenWorld, onGoChapter }: Props) {
  const openPostInterview = useAssistantStore((s) => s.actions.onOpenPostInterview);
  const [bp, setBp] = useState<Blueprint | null>(null);
  const [bible, setBible] = useState<StoryBible | null>(null);
  const [totalWords, setTotalWords] = useState(0);
  const [lengthType, setLengthType] = useState<'long' | 'medium' | 'short' | 'script'>('long');
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [migrating, setMigrating] = useState(false);
  const [absorbing, setAbsorbing] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>('progress');
  const [showSettings, setShowSettings] = useState(false);
  const [classic, setClassic] = useState(false);
  const [states, setStates] = useState<ChapterState[]>();
  const loadId = useRef(0);

  const [wordCount, setWordCount] = useState<number | null>(null);
  const [customWord, setCustomWord] = useState('');
  const [savingWord, setSavingWord] = useState(false);

  const [importView, setImportView] = useState<ImportView>('ops');
  const [parsing, setParsing] = useState(false);
  const [parseElapsed, setParseElapsed] = useState(0);
  const [materials, setMaterials] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!parsing) { setParseElapsed(0); return; }
    const t0 = Date.now();
    const timer = window.setInterval(() => setParseElapsed(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [parsing]);
  const [pendingBp, setPendingBp] = useState<Blueprint | null>(null);
  const [absorbDraft, setAbsorbDraft] = useState<Blueprint | null>(null);
  const [absorbDrifts, setAbsorbDrifts] = useState<Blueprint['drifts']>([]);
  // 草案是基于哪一版大纲生成的：应用时回传（条件更新），中途被改过就 409 而不是覆盖
  const [absorbBaseVersion, setAbsorbBaseVersion] = useState<number | undefined>();
  // 写章前「本场戏」预览浮层
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewData, setPreviewData] = useState<{ chapter: number; summary: string; anchors: string } | null>(null);

  const load = async () => {
    const id = ++loadId.current;
    setLoading(true);
    try {
      const [bpRes, wcRes] = await Promise.all([
        getBlueprint(storyId, true),
        getChapterWordCount(storyId),
      ]);
      const book = bpRes.bible ?? (await getStoryBible(storyId)).bible;
      if (id !== loadId.current) return;
      setStates(bpRes.chapter_states);
      setBp(bpRes.blueprint);
      setBible(book);
      setTotalWords(bpRes.total_words);
      setLengthType(bpRes.length_type);
      setWordCount(wcRes.word_count);
      // 不做自动补全：加载完成后内容保持稳定（AI 补全会触发内容变化）。
      // 缺章纲/卷纲时由用户点击「懒懒补全章纲」手动触发。
    } catch {
      if (id === loadId.current) setBp(null);
    } finally {
      if (id === loadId.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      setClassic(false);
      void load();
    }
    return () => { loadId.current++; };
  }, [open, storyId]);

  const handleGenerate = async () => {
    setGenerating(true);
    try {
      const res = await generateBlueprint(storyId);
      setBp(res.blueprint);
      toast.success('创作大纲已生成');
    } catch (err: unknown) {
      toast.error('大纲生成失败', { description: err instanceof Error ? err.message : '请重试' });
    } finally {
      setGenerating(false);
    }
  };

  const handleUpgrade = async () => {
    setMigrating(true);
    try {
      await upgradeLength(storyId);
      setLengthType('long');
      toast.success('已升级为长篇，大纲已自动分卷');
      await load();
    } catch (err: unknown) {
      toast.error('升级失败', { description: err instanceof Error ? err.message : '请重试' });
    } finally {
      setMigrating(false);
    }
  };

  const handleAbsorb = async () => {
    setAbsorbing(true);
    try {
      const res = await absorbBlueprint(storyId);
      setAbsorbDraft(res.draft);
      setAbsorbDrifts(res.drifts ?? []);
      setAbsorbBaseVersion(res.base_version);
      toast.success('回填草案已生成', { description: (res.drifts?.length ?? 0) > 0 ? `发现 ${res.drifts!.length} 处漂移，请过目确认` : '请确认后应用' });
    } catch (err: unknown) {
      toast.error('回填失败', { description: err instanceof Error ? err.message : '请重试' });
    } finally {
      setAbsorbing(false);
    }
  };

  const commitAbsorb = async () => {
    if (!absorbDraft) return;
    try {
      await saveBlueprint(storyId, absorbDraft, absorbBaseVersion);
      setBp(absorbDraft);
      setAbsorbDraft(null);
      setAbsorbDrifts([]);
      setAbsorbBaseVersion(undefined);
      toast.success('回填已应用');
      await load();
    } catch (err: unknown) {
      // 409 = 生成草案到现在这段时间，大纲被别处改过（AI 滚动 / 补全 / 另一个标签页）。
      // 草案先留着别丢，重新生成一次即可拿到基于最新版的新草案。
      const conflict = err instanceof ApiError && err.status === 409;
      toast.error(conflict ? '大纲已被别处更新' : '应用失败', {
        description: conflict
          ? '这份回填草案基于旧版本。已保留草案，请重新生成后再应用。'
          : err instanceof Error
            ? err.message
            : '',
      });
    }
  };

  const handleCardSaved = (chapter: number, card: Partial<ChapterCard>, version?: number) => {
    setBp((prev) => {
      if (!prev) return prev;
      const isLong = prev.length_type === 'long';
      const acts = (prev.acts ?? []).map((act) =>
        isLong
          ? {
              ...act,
              volumes: (act.volumes ?? []).map((v) => ({
                ...v,
                chapters: (v.chapters ?? []).map((c) => (c.number === chapter ? { ...c, ...card } : c)),
              })),
            }
          : { ...act, chapters: (act.chapters ?? []).map((c) => (c.number === chapter ? { ...c, ...card } : c)) },
      );
      return { ...prev, acts, version: version ?? prev.version };
    });
  };

  const handleStorySaved = (chapter: number, story: string, version?: number) => {
    setBp((prev) => {
      if (!prev) return prev;
      const isLong = prev.length_type === 'long';
      const acts = (prev.acts ?? []).map((act) =>
        isLong
          ? {
              ...act,
              volumes: (act.volumes ?? []).map((v) => ({
                ...v,
                chapters: (v.chapters ?? []).map((c) => (c.number === chapter ? { ...c, story } : c)),
              })),
            }
          : { ...act, chapters: (act.chapters ?? []).map((c) => (c.number === chapter ? { ...c, story } : c)) },
      );
      return { ...prev, acts, version: version ?? prev.version };
    });
  };

  const handlePreviewAnchors = async () => {
    setPreviewLoading(true);
    setShowSettings(false);
    try {
      const res = await previewAnchors(storyId, (chapterNumber ?? 0) + 1);
      setPreviewData(res);
    } catch (err: unknown) {
      toast.error('预览失败', { description: err instanceof Error ? err.message : '' });
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleParseMaterials = async () => {
    const filled = Object.fromEntries(Object.entries(materials).filter(([, v]) => v.trim()));
    if (Object.keys(filled).length === 0) {
      toast.error('请先粘贴至少一份材料');
      return;
    }
    setParsing(true);
    try {
      const res = await parseBlueprintMaterials(filled, lengthType);
      setPendingBp(res.blueprint);
      setImportView('preview');
      setShowSettings(true); // 若作者中途收起弹窗，解析完自动弹回确认预览
    } catch (err: unknown) {
      toast.error('解析失败', { description: err instanceof Error ? err.message : '请重试' });
    } finally {
      setParsing(false);
    }
  };

  const commitPending = async () => {
    if (!pendingBp) return;
    try {
      await saveBlueprint(storyId, pendingBp);
      setBp(pendingBp);
      setPendingBp(null);
      setImportView('ops');
      setMaterials({});
      toast.success('大纲已导入');
      await load();
    } catch (err: unknown) {
      toast.error('保存失败', { description: err instanceof Error ? err.message : '' });
    }
  };

  const saveWord = async (value: number) => {
    if (!storyId || !Number.isFinite(value)) return;
    setSavingWord(true);
    try {
      const res = await updateChapterWordCount(storyId, value);
      setWordCount(res.word_count);
      setCustomWord('');
      toast.success(`每章目标字数已设为 ${res.word_count} 字`);
    } catch {
      toast.error('保存失败');
    } finally {
      setSavingWord(false);
    }
  };

  const ch = chapterNumber ?? 0;
  // 大纲进度锚点 = 最新已写章节（不是用户当前浏览的章）。
  // 用户回头看第5章时，大纲应展示最新进度（当前卷/下一章），而不是第5章。
  const anchorCh = Math.max(ch, bp?.progress?.latest_chapter ?? bp?.progress?.written_chapters ?? 0);
  const groups = useMemo(() => {
    const g: Record<string, TabKey[]> = {};
    for (const t of TABS) (g[t.group] ??= []).push(t.key);
    return g;
  }, []);

  const hasContent = bp && (
    bp.full_story || bp.premise || bp.acts?.length || bp.discipline?.length || bp.characters_state?.length || bp.foreshadowing?.length || bp.rules?.length
  );
  const sealText = `${LENGTH_LABEL[lengthType] ?? '长篇'}${totalWords > 0 ? ` · ${(totalWords / 10000).toFixed(1)}万字` : ''}`;

  if (open && !classic && !loading && hasContent && bp) {
    return <OutlineWorkspace
      key={storyId} startChapter={planStart?.chapterNumber} storyId={storyId} title={storyTitle || '本书'} bp={bp} states={states}
      bible={bible} totalWords={totalWords} onChange={setBp}
      onClose={onClose} onGoChapter={onGoChapter} onOpenWorld={onOpenWorld}
      onClassic={(key) => { setActiveTab(key); setClassic(true); setShowSettings(false); }}
    />;
  }

  return (
    <AppModal title="创作大纲" description="把接下来的故事、角色与伏笔理清楚。" mascot onClose={onClose} size="3xl" className="bp-modal-card"
      actions={classic && <button className="popup-secondary" onClick={() => setClassic(false)}>返回大纲工作台</button>}
      footer={<>
      {/* 卷末回填草案确认条（AI 起草 → 作者过目 → 才落库） */}
      {absorbDraft && (
        <div className="bp5-absorb">
          <span className="pop-msg" style={{ margin: 0 }}>
            卷末回填草案已生成{(absorbDrifts?.length ?? 0) > 0 ? ` · 发现 ${absorbDrifts!.length} 处漂移` : ''}
          </span>
          {(absorbDrifts?.length ?? 0) > 0 && (
            <div className="bp5-drifts">
              {absorbDrifts!.slice(0, 3).map((d, i) => (
                <div key={i}>第{d.chapter ?? '?'}章：{d.rule} → 实际 {d.actual}</div>
              ))}
            </div>
          )}
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" onClick={() => { setAbsorbDraft(null); setAbsorbDrifts([]); setAbsorbBaseVersion(undefined); }}>丢弃</button>
            <button className="btn primary" onClick={() => void commitAbsorb()}>确认应用（更新人物/伏笔状态）</button>
          </div>
        </div>
      )}

      {/* 底部轻量操作条 */}
      <div className="bp5-footer">
        <span className="seal">{sealText}</span>
        {lengthType === 'short' && totalWords > SHORT_MAX_CHARS && (
          <button className="ghost" onClick={() => void handleUpgrade()} disabled={migrating}>
            {migrating ? '升级中…' : '超出短篇范围 · 升级为长篇'}
          </button>
        )}
      </div>
      </>}
    >
      <div className="split">
        {hasContent && (
          <aside className="side">
            {Object.entries(groups).map(([group, keys]) => (
              <div key={group}>
                <div className="group-label">{group}</div>
                {keys.map((k) => (
                  <button key={k} className={`nav-item ${activeTab === k ? 'on' : ''}`} onClick={() => setActiveTab(k)}>
                    {ICONS[k]}<span>{TABS.find((t) => t.key === k)!.label}</span>
                    {tabCount(bp, k) > 0 && <span className="count">{tabCount(bp, k)}</span>}
                  </button>
                ))}
              </div>
            ))}
          </aside>
        )}

        <div className="content">
          {/* 本场戏预览浮层：写下一章将注入的锚点（可解释注入） */}
          {previewData && (
            <div className="settings-pop">
              <div className="pop-head">
                <Compass size={14} />
                <span className="pop-title">本场戏 · 写第{previewData.chapter}章 AI 将记得这些</span>
                <button className="modal-close" style={{ marginLeft: 'auto' }} onClick={() => setPreviewData(null)}>
                  <X size={14} />
                </button>
              </div>
              <pre className="anchor-pre">{previewData.anchors}</pre>
            </div>
          )}
          {loading ? (
            <div className="bp5-loading"><Loader2 size={20} className="animate-spin" /></div>
          ) : !hasContent && planStart ? (
            <ChapterPlanCard storyId={storyId} chapterNumber={planStart.chapterNumber} onClose={onClose} />
          ) : !hasContent ? (
            <div className="bp5-empty">
              <Map size={26} />
              <p>还没有创作大纲</p>
              <p className="bp5-empty-sub">可直接导入已有设定材料，或让懒懒帮你生成整部作品大纲</p>
              <div className="bp5-empty-actions">
                <button
                  type="button"
                  className="pn-btn"
                  onClick={() => {
                    setPreviewData(null);
                    setShowSettings(true);
                    setImportView('form');
                  }}
                >
                  <FileUp size={13} /> 导入创作材料
                </button>
                <button
                  type="button"
                  className="pn-btn primary"
                  disabled={generating}
                  onClick={() => void handleGenerate()}
                >
                  {generating && <Loader2 size={13} className="animate-spin" />}
                  {generating ? '生成中…' : '懒懒生成创作大纲'}
                </button>
                {openPostInterview && (
                  <button
                    type="button"
                    className="pn-btn"
                    onClick={() => { onClose(); openPostInterview(); }}
                  >
                    <MessageSquareText size={13} /> 读已写前文访谈定纲
                  </button>
                )}
                <button type="button" className="pn-btn" onClick={onOpenWorld}>
                  <Globe2 size={13} /> 世界观
                </button>
              </div>
            </div>
          ) : (
            <TabContent tab={activeTab} bp={bp!} bible={bible} ch={anchorCh} storyId={storyId}
              onOpenWorld={onOpenWorld}
              onToggleSettings={() => { setPreviewData(null); setShowSettings((s) => !s); }}
              showSettings={showSettings}
              onGoChapter={onGoChapter}
              onStorySaved={handleStorySaved}
              onCardSaved={handleCardSaved}
              onClose={onClose}
              onBpChange={setBp} />
          )}
        </div>
      </div>

      {showSettings && (
        <AppModal
          title={importView === 'preview' && pendingBp ? '确认导入大纲' : importView === 'form' ? '导入创作材料' : '大纲设定'}
          description={importView === 'form' ? '把已有的设定、章纲或人物资料粘贴到下方任意一栏，懒懒会整理成结构化创作大纲，确认后才会覆盖写入。' : undefined}
          onClose={() => {
            setShowSettings(false);
            setImportView('ops');
          }}
          size="xl"
          className="bp-settings-modal"
        >
          {importView === 'preview' && pendingBp ? (
            <div className="bp-import-preview">
              <p className="pop-msg">解析完成 · 请核对规模后再导入</p>
              <p className="pop-stats">
                篇纲 {pendingBp.acts?.length ?? 0} 卷 · 节拍 {pendingBp.beats?.length ?? 0} 段 ·
                伏笔 {pendingBp.foreshadowing?.length ?? 0} · 人物 {pendingBp.characters_state?.length ?? 0} ·
                规则 {pendingBp.rules?.length ?? 0} · 纪律 {pendingBp.discipline?.length ?? 0}
              </p>
              <div className="bp-import-actions">
                <button type="button" className="popup-secondary" onClick={() => { setPendingBp(null); setImportView('form'); }}>返回修改</button>
                <button type="button" className="popup-primary" onClick={() => void commitPending()}>确认导入大纲</button>
              </div>
            </div>
          ) : importView === 'form' ? (
            <>
              <div className="bp-import-grid">
                {IMPORT_FIELDS.map(([key, ph]) => (
                  <label key={key} className="bp-import-field">
                    <span>{key}</span>
                    <textarea rows={4} placeholder={ph} value={materials[key] ?? ''}
                      onChange={(e) => setMaterials((m) => ({ ...m, [key]: e.target.value }))} />
                  </label>
                ))}
              </div>
              <div className="bp-import-actions">
                <button type="button" className="popup-secondary" onClick={() => { setShowSettings(false); setImportView('ops'); }}>{parsing ? '先收起，后台继续' : '取消'}</button>
                <button type="button" className="popup-primary" disabled={parsing || !Object.values(materials).some(v => v.trim())} onClick={() => void handleParseMaterials()}>
                  {parsing && <Loader2 size={13} className="animate-spin" />}
                  {parsing ? `解析中（已等待 ${parseElapsed} 秒）…` : '懒懒解析为创作大纲'}
                </button>
              </div>
            </>
          ) : (
            <div className="bp-ops-panel">
              <div className="bp-ops-row">
                <span className="bp-ops-label">每章字数</span>
                {WORD_COUNT_PRESETS.map((w) => (
                  <button key={w} className={`word-btn ${wordCount === w ? 'on' : ''}`} onClick={() => void saveWord(w)} disabled={savingWord}>{w}</button>
                ))}
                <input type="number" min={500} max={20000} step={100} value={customWord}
                  onChange={(e) => setCustomWord(e.target.value)} placeholder="自定义" className="word-input" />
                <button className="popup-secondary trash-btn-sm" onClick={() => void saveWord(Number(customWord))} disabled={savingWord || !customWord}>应用</button>
              </div>
              <div className="bp-ops-grid">
                <button type="button" className="popup-secondary" onClick={() => void handlePreviewAnchors()} disabled={previewLoading}>
                  {previewLoading ? <Loader2 size={13} className="animate-spin" /> : <Compass size={13} />}
                  {previewLoading ? '读取中…' : '本场戏预览'}
                </button>
                <button type="button" className="popup-secondary" onClick={() => { setImportView('form'); }}>
                  <FileUp size={13} /> 导入材料
                </button>
                <button type="button" className="popup-secondary" onClick={() => void handleGenerate()} disabled={generating}>
                  {generating && <Loader2 size={13} className="animate-spin" />}
                  {generating ? '生成中…' : '懒懒生成创作大纲'}
                </button>
                <button type="button" className="popup-secondary" onClick={() => void handleAbsorb()} disabled={absorbing}>
                  {absorbing ? <Loader2 size={13} className="animate-spin" /> : <FlaskConical size={13} />}
                  {absorbing ? '回填中…' : '卷末回填'}
                </button>
                {openPostInterview && (
                  <button type="button" className="popup-secondary" onClick={() => { onClose(); openPostInterview(); }}>
                    <MessageSquareText size={13} />
                    读正文访谈调纲
                  </button>
                )}
              </div>
            </div>
          )}
        </AppModal>
      )}
    </AppModal>
  );
}

function tabCount(bp: Blueprint | null, tab: TabKey): number {
  if (!bp) return 0;
  switch (tab) {
    case 'story': return bp.full_story ? 1 : 0;
    case 'acts': return bp.acts?.length ?? 0;
    case 'beats': return bp.beats?.length ?? 0;
    case 'foreshadowing': return bp.foreshadowing?.filter((f) => f.status !== 'resolved').length ?? 0;
    case 'characters': return bp.characters_state?.length ?? 0;
    case 'ability': return bp.ability_state?.length ?? 0;
    case 'rules': return bp.rules?.length ?? 0;
    case 'discipline': return bp.discipline?.length ?? 0;
    default: return 0;
  }
}

/* ─── 卡片 ─── */
interface CardActions {
  storyId: number;
  showSettings: boolean;
  onOpenWorld: () => void;
  onToggleSettings: () => void;
}

function CardHead({ title, note, legend, actions }: { title: string; note?: React.ReactNode; legend?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="card-head">
      <span className="card-title">{title}</span>
      {note && <span className="card-note">{note}</span>}
      {legend && <span className="legend">{legend}</span>}
      {actions && <span className="card-actions">{actions}</span>}
    </div>
  );
}

function CardOps({ showSettings, onOpenWorld, onToggleSettings }: Omit<CardActions, 'storyId'>) {
  return (
    <>
      <button className="ghost-btn" onClick={onToggleSettings}>
        <Settings size={13} /> {showSettings ? '关闭设定' : '大纲设定'}
      </button>
      <button className="ghost-btn" onClick={onOpenWorld}><Globe2 size={13} /> 世界观</button>
    </>
  );
}

function StoryCard({ bp, bible, ops }: { bp: Blueprint; bible: StoryBible | null; ops: React.ReactNode }) {
  const contract = bible?.creation_contract;
  const fullStory = bp.full_story || contract?.full_story || bible?.full_story;
  const mainline = contract?.mainline || bible?.mainline || {};
  return (
    <div>
      <CardHead title="完整故事" note="先看整本书，再看人物与设定" actions={ops} />
      {fullStory ? (
        <div className="bp-full-story">
          {fullStory.split(/\n+/).filter(Boolean).map((paragraph, index) => (
            <p key={index}>{paragraph}</p>
          ))}
        </div>
      ) : (
        <div className="empty">
          还没有完整故事总览。重新生成规划时，懒懒会先写清“从开局到结局发生什么”，
          再把人物、伏笔和章节展开。
        </div>
      )}
      {Object.values(mainline).some(Boolean) && (
        <div className="bp-mainline">
          {mainline.opening && <div><b>开局</b><span>{mainline.opening}</span></div>}
          {mainline.midpoint && <div><b>转折</b><span>{mainline.midpoint}</span></div>}
          {mainline.ending && <div><b>结局</b><span>{mainline.ending}</span></div>}
        </div>
      )}
      {bp.premise && <div className="bp-story-premise"><b>一句话主线</b><span>{bp.premise}</span></div>}
    </div>
  );
}

function CharactersCard({ bp, bible, ops }: { bp: Blueprint; bible: StoryBible | null; ops: React.ReactNode }) {
  const contract = bible?.creation_contract;
  const contractCharacters = contract?.characters ?? [];
  const stateById = new globalThis.Map(
    (bp.characters_state ?? []).map((character) => [
      String(character.character_id || character.name || ''),
      character,
    ]),
  );
  return (
    <div>
      <CardHead title="人物" note="建书时确认的稳定人物卡 · 当前状态随正文更新" actions={ops} />
      {contractCharacters.length > 0 ? (
        <div className="bp-character-cards">
          {contractCharacters.map((character, index) => {
            const current = stateById.get(String(character.character_id || character.name || ''));
            const profile = character.profile || {};
            return (
              <article className="bp-character-card" key={character.character_id || `${character.name}-${index}`}>
                <div className="bp-character-head">
                  <b>{character.name || '未命名角色'}</b>
                  <span>
                    {ROLE_LABEL[character.role_type || ''] || character.role || '角色'}
                  </span>
                  {character.status && <em>{character.status}</em>}
                </div>
                {character.aliases?.length ? <div className="bp-character-alias">别名：{character.aliases.join('、')}</div> : null}
                <div className="bp-character-profile">
                  {profile.desire && <div><b>渴望</b><span>{profile.desire}</span></div>}
                  {profile.fear && <div><b>恐惧</b><span>{profile.fear}</span></div>}
                  {profile.drive && <div><b>驱动</b><span>{profile.drive}</span></div>}
                  {profile.speech && <div><b>说话</b><span>{profile.speech}</span></div>}
                  {profile.mannerism && <div><b>动作</b><span>{profile.mannerism}</span></div>}
                  {profile.function && <div><b>作用</b><span>{profile.function}</span></div>}
                </div>
                {(current?.state || character.initial_state) && (
                  <div className="bp-character-state">当前：{current?.state || character.initial_state}</div>
                )}
              </article>
            );
          })}
        </div>
      ) : (bp.characters_state?.length ?? 0) > 0 ? (
        <div>
          {bp.characters_state!.map((character, index) => (
            <div key={character.character_id || index} className="char">
              <div className="name-row">
                <span className="name">{character.name}</span>
                {character.role && <span className="role">{character.role}</span>}
              </div>
              {character.state && <div className="state">{character.state}</div>}
            </div>
          ))}
        </div>
      ) : <div className="empty">暂无人物卡 · 建书规划会自动生成，正文抽取会补充当前状态</div>}
    </div>
  );
}

function TabContent({ tab, bp, bible, ch, storyId, showSettings, onOpenWorld, onToggleSettings, onGoChapter, onStorySaved, onCardSaved, onClose, onBpChange }: { tab: TabKey; bp: Blueprint; bible: StoryBible | null; ch: number; storyId: number; showSettings: boolean; onOpenWorld: () => void; onToggleSettings: () => void; onGoChapter?: (chapterNumber: number) => void; onStorySaved?: (chapter: number, story: string, version?: number) => void; onCardSaved?: (chapter: number, card: Partial<ChapterCard>, version?: number) => void; onClose?: () => void; onBpChange?: (bp: Blueprint) => void }) {
  const ops = <CardOps showSettings={showSettings} onOpenWorld={onOpenWorld} onToggleSettings={onToggleSettings} />;
  switch (tab) {
    case 'story':
      return <StoryCard bp={bp} bible={bible} ops={ops} />;
    case 'progress':
      return <ProgressCard bp={bp} ch={ch} storyId={storyId} onOpenWorld={onOpenWorld} showSettings={showSettings} onToggleSettings={onToggleSettings} onGoChapter={onGoChapter} onStorySaved={onStorySaved} onCardSaved={onCardSaved} onClose={onClose} onBpChange={onBpChange} />;
    case 'acts':
      return <ActsCard bp={bp} ch={ch} ops={ops} />;
    case 'beats':
      return <BeatsCard bp={bp} ops={ops} />;
    case 'foreshadowing':
      return <ForeshadowingCard bp={bp} bible={bible} ops={ops} />;
    case 'premise':
      return (
        <div>
          <CardHead title="主线" note="一句话主线 · 长线谜团" actions={ops} />
          {bp.premise ? <p className="premise">{bp.premise}</p> : <div className="empty">暂无主线素材</div>}
          {(bp.mysteries?.length ?? 0) > 0 && (
            <div className="mysteries">
              {bp.mysteries!.map((m, i) => (
                <div key={i} className="mystery"><span className="idx">{i + 1}</span><span>{m}</span></div>
              ))}
            </div>
          )}
        </div>
      );
    case 'rules':
      return (
        <div>
          <CardHead title="规则" note="世界核心规则 · 铁律 · 写章注入" actions={ops} />
          {(bp.rules?.length ?? 0) > 0 ? (
            <div className="rules">
              {bp.rules!.map((r, i) => (
                <div key={i} className="rule"><span className="no">{String(i + 1).padStart(2, '0')}</span><span>{r}</span></div>
              ))}
            </div>
          ) : <div className="empty">暂无规则（来自设定材料解析/圣经同步）</div>}
        </div>
      );
    case 'characters':
      return <CharactersCard bp={bp} bible={bible} ops={ops} />;
    case 'ability':
      return (
        <div>
          <CardHead title="能力状态" note="能力 · 限制 · 代价" actions={ops} />
          {(bp.ability_state?.length ?? 0) > 0 ? (
            bp.ability_state!.map((a, i) => (
              <div key={i} className="ability" style={{ marginBottom: 10 }}>
                <div className="name">{a.ability}{a.status && <span className="tag">{a.status}</span>}</div>
                <div className="row">
                  {(a.limit || a.cost) && (
                    <>
                      {a.limit && <div className="cell"><div className="label">限制</div><div className="value">{a.limit}</div></div>}
                      {a.cost && <div className="cell"><div className="label">代价</div><div className="value">{a.cost}</div></div>}
                    </>
                  )}
                </div>
              </div>
            ))
          ) : <div className="empty">暂无能力状态</div>}
        </div>
      );
    case 'forbidden':
      return (
        <div>
          <CardHead title="禁止提前" note="写章锚点 · 最高约束" actions={ops} />
          {(bp.progress?.forbidden?.length ?? 0) > 0 ? (
            <div className="forbidden">
              <div className="list">
                {bp.progress!.forbidden!.map((f, i) => (
                  <div key={i} className="item">{f}</div>
                ))}
              </div>
            </div>
          ) : <div className="empty">暂无禁止事项</div>}
        </div>
      );
    case 'discipline':
      return (
        <div>
          <CardHead title="创作纪律" note="写章锚点注入" actions={ops} />
          {(bp.discipline?.length ?? 0) > 0 ? (
            <div className="disc">
              {bp.discipline!.map((d, i) => (
                <div key={i} className="item">{d}</div>
              ))}
            </div>
          ) : <div className="empty">暂无纪律 · 懒懒生成/材料解析沉淀</div>}
        </div>
      );
    default:
      return null;
  }
}

function ProgressCard({ bp, ch, storyId, showSettings, onOpenWorld, onToggleSettings, onGoChapter, onStorySaved, onCardSaved, onClose, onBpChange }: { bp: Blueprint; ch: number; storyId: number; showSettings: boolean; onOpenWorld: () => void; onToggleSettings: () => void; onGoChapter?: (chapterNumber: number) => void; onStorySaved?: (chapter: number, story: string, version?: number) => void; onCardSaved?: (chapter: number, card: Partial<ChapterCard>, version?: number) => void; onClose?: () => void; onBpChange?: (bp: Blueprint) => void }) {
  const p = bp.progress ?? {};
  const written = p.written_chapters ?? 0;
  const target = bp.spec?.total_chapters ?? 0;

  return (
    <div>
      <CardHead title="进度" note={`已写 ${written} 章${target > 0 ? ` · 目标 ${target} 章` : ''}${p.current_volume ? ` · ${p.current_volume}进行中` : ''}`}
        actions={<CardOps showSettings={showSettings} onOpenWorld={onOpenWorld} onToggleSettings={onToggleSettings} />} />
      <ChapterTimeline bp={bp} ch={ch} storyId={storyId} onGoChapter={onGoChapter} onStorySaved={onStorySaved} onCardSaved={onCardSaved} onClose={onClose} onBpChange={onBpChange} />
      {(bp.drifts?.length ?? 0) > 0 && (
        <div className="forbidden" style={{ marginTop: 12 }}>
          <div className="p-label" style={{ marginBottom: 6 }}>漂移检测（卷末回填发现）</div>
          <div className="list">
            {bp.drifts!.map((d, i) => (
              <div key={i} className="item">第{d.chapter ?? '?'}章：{d.rule} → 实际 {d.actual}</div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function cardFromChapter(c: BlueprintChapter | null): ChapterCard {
  return {
    role: c?.role ?? '',
    pov_character: c?.pov_character ?? '',
    purpose: c?.purpose ?? '',
    start_state: c?.start_state ?? '',
    end_state: c?.end_state ?? '',
    key_events: Array.isArray(c?.key_events) ? c!.key_events! : [],
    must_avoid: Array.isArray(c?.must_avoid) ? c!.must_avoid! : [],
    suspense_hook: c?.suspense_hook ?? '',
  };
}

function linesToList(text: string): string[] {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

function ChapterTimeline({ bp, ch, storyId, onGoChapter, onStorySaved, onCardSaved, onClose, onBpChange }: { bp: Blueprint; ch: number; storyId: number; onGoChapter?: (n: number) => void; onStorySaved?: (chapter: number, story: string, version?: number) => void; onCardSaved?: (chapter: number, card: Partial<ChapterCard>, version?: number) => void; onClose?: () => void; onBpChange?: (bp: Blueprint) => void }) {
  const requestShortOutline = useAssistantStore((s) => s.requestShortOutline);
  const [preview, setPreview] = useState<BlueprintChapter | null>(null);
  const [anchors, setAnchors] = useState<string | null>(null);
  const [loadingAnchor, setLoadingAnchor] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editText, setEditText] = useState('');
  const [savingStory, setSavingStory] = useState(false);
  const [editingCard, setEditingCard] = useState(false);
  const [cardDraft, setCardDraft] = useState<ChapterCard>(() => cardFromChapter(null));
  const [keyEventsText, setKeyEventsText] = useState('');
  const [mustAvoidText, setMustAvoidText] = useState('');
  const [fillingCard, setFillingCard] = useState(false);
  const [savingCard, setSavingCard] = useState(false);
  const trackRef = useRef<HTMLDivElement>(null);
  const curRef = useRef<HTMLDivElement>(null);
  const isLong = bp.length_type === 'long';
  const cap = bp.spec?.total_chapters ?? 0;
  const chapters = useMemo(() => {
    const out: BlueprintChapter[] = [];
    for (const act of bp.acts ?? []) {
      if (isLong) {
        for (const vol of act.volumes ?? []) out.push(...(vol.chapters ?? []));
      } else {
        out.push(...(act.chapters ?? []));
      }
    }
    return out.filter((c) => c.number != null);
  }, [bp, isLong]);
  // 每章所属卷名（跨卷渲染分隔标签用）
  const volOf = (() => {
    const m: Record<number, string> = {};
    for (const act of bp.acts ?? []) {
      if (isLong) {
        for (const v of act.volumes ?? []) {
          for (const c of v.chapters ?? []) {
            if (c.number != null) m[c.number] = `${act.name ?? ''}${v.name ? ' · ' + v.name : ''}`;
          }
        }
      } else {
        for (const c of act.chapters ?? []) {
          if (c.number != null) m[c.number] = act.name ?? '';
        }
      }
    }
    return m;
  })();
  const curAct = bp.acts?.find((a) => {
    const r = a.range ?? [0, 0];
    return ch >= r[0] && ch <= r[1];
  });
  // 打开即滚动定位到当前章（整书横向滑动，不再翻页）
  useEffect(() => {
    const track = trackRef.current;
    const cur = curRef.current;
    if (!track || !cur) return;
    const tRect = track.getBoundingClientRect();
    const cRect = cur.getBoundingClientRect();
    track.scrollTo({
      left: track.scrollLeft + (cRect.left - tRect.left) - (tRect.width - cRect.width) / 2,
      behavior: 'smooth',
    });
  }, [ch, chapters]);
  const pick = async (c: BlueprintChapter) => {
    const num = c.number ?? 0;
    setPreview(c);
    setAnchors(c.story ?? null);
    setLoadingAnchor(!c.story);
    setEditing(false);
    setEditingCard(false);
    if (!c.story) {
      // 已写章不需要 AI 构思（正文即章纲）；只有未写章才生成「这章要写什么」
      if (num <= (bp.progress?.written_chapters ?? 0)) {
        setAnchors('本章已写完，正文即章纲（卷末回填会更新本章概要）');
        setLoadingAnchor(false);
      } else {
        try {
          const res = await generateChapterStory(storyId, num);
          setAnchors(res.story);
          onStorySaved?.(num, res.story, res.version);
        } catch {
          setAnchors('（本章故事生成失败，请重试）');
        } finally {
          setLoadingAnchor(false);
        }
      }
    }
  };
  const handleSaveStory = async () => {
    if (!preview || !editText.trim()) return;
    setSavingStory(true);
    try {
      const res = await saveChapterStory(storyId, preview.number!, editText.trim(), bp.version);
      const story = editText.trim();
      setAnchors(story);
      setPreview({ ...preview, story });
      setEditing(false);
      onStorySaved?.(preview.number!, story, res.version);
      toast.success('本章故事已保存');
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        toast.error('大纲已更新，本次未覆盖', { description: '编辑文字仍在，请核对最新章节规划后重试。' });
        try {
          const latest = (await getBlueprint(storyId)).blueprint;
          onBpChange?.(latest);
          const current = latest.acts?.flatMap((act) =>
            latest.length_type === 'long'
              ? (act.volumes ?? []).flatMap((volume) => volume.chapters ?? [])
              : (act.chapters ?? []),
          ).find((chapter) => chapter.number === preview.number);
          if (current) setPreview(current);
        } catch {
          // 编辑文字仍保留；下一次保存会继续按旧版本拒绝，不会误覆盖。
        }
      } else {
        toast.error('保存失败');
      }
    } finally {
      setSavingStory(false);
    }
  };

  // 打开即自动展示当前章「这章要讲什么」：写作时无需手动点方框
  useEffect(() => {
    const cur = chapters.find((c) => c.number === ch);
    if (cur) void pick(cur);
     
  }, [ch]);

  const openCardEditor = () => {
    if (!preview) return;
    const card = cardFromChapter(preview);
    setCardDraft(card);
    setKeyEventsText(card.key_events.join('\n'));
    setMustAvoidText(card.must_avoid.join('\n'));
    setEditing(false);
    setEditingCard(true);
  };

  const handleFillCard = async () => {
    if (!preview?.number) return;
    setFillingCard(true);
    try {
      const res = await generateChapterCard(storyId, preview.number, true);
      setPreview((prev) => (prev ? { ...prev, ...res.card } : prev));
      onCardSaved?.(preview.number, res.card, res.version);
      if (res.filled_fields.length > 0) {
        toast.success(`已补全 ${res.filled_fields.length} 个空字段`);
      } else {
        toast.info('当前设计卡字段已齐全');
      }
    } catch {
      toast.error('设计卡补全失败，请重试');
    } finally {
      setFillingCard(false);
    }
  };

  const handleSaveCard = async () => {
    if (!preview?.number) return;
    setSavingCard(true);
    const payload: ChapterCard = {
      ...cardDraft,
      key_events: linesToList(keyEventsText),
      must_avoid: linesToList(mustAvoidText),
    };
    try {
      const res = await saveChapterCard(storyId, preview.number, payload, bp.version);
      setPreview((prev) => (prev ? { ...prev, ...res.card } : prev));
      onCardSaved?.(preview.number, res.card, res.version);
      setEditingCard(false);
      toast.success('章节设计卡已保存');
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        toast.error('大纲已更新，本次未覆盖', { description: '卡片编辑仍在，请核对后重试。' });
        try {
          const latest = (await getBlueprint(storyId)).blueprint;
          onBpChange?.(latest);
        } catch { /* ignore */ }
      } else {
        toast.error('设计卡保存失败');
      }
    } finally {
      setSavingCard(false);
    }
  };

  const handleBringToOutline = () => {
    if (!preview?.number) return;
    onClose?.();
    requestShortOutline(storyId, preview.number, 'generate');
  };

  const handleRegenerate = async () => {
    if (!preview) return;
    setLoadingAnchor(true);
    try {
      const res = await generateChapterStory(storyId, preview.number!, true);
      setAnchors(res.story);
      setPreview({ ...preview, story: res.story });
      onStorySaved?.(preview.number!, res.story, res.version);
      toast.success('已重新生成本章故事');
    } catch {
      toast.error('重新生成失败，请重试');
    } finally {
      setLoadingAnchor(false);
    }
  };

  const curGoal = curAct?.volumes?.[0]?.goal || curAct?.goal || '';
  const needChapters = (bp.acts ?? []).some((a) =>
    (a.volumes ?? []).some((v) => !v.goal || !v.climax) ||
    (a.chapters ?? []).some((c) => !c.name || !c.summary) ||
    (a.volumes ?? []).some((v) => (v.chapters ?? []).some((c) => !c.name || !c.summary)),
  );
  const [completing, setCompleting] = useState(false);
  const handleComplete = async () => {
    setCompleting(true);
    try {
      const res = await completeChapters(storyId);
      onBpChange?.(res.blueprint);
      toast.success('卷纲/章纲已补全');
    } catch {
      toast.error('章纲补全失败');
    } finally {
      setCompleting(false);
    }
  };

  if (chapters.length === 0) return null;

  return (
    <div className="bp-flow">
      <div className="bp-flow-head">
        <span className="bp-flow-vol">{curAct?.name ?? '全书'}</span>
        <span className="bp-flow-range">{curAct?.range ? `第 ${curAct.range[0]} ~ ${curAct.range[1]} 章` : ''}</span>
        <span className="bp-flow-hint">点方框看这章要写什么</span>
      </div>
      {curGoal && <div className="bp-flow-goal">卷纲：{curGoal}</div>}
      {needChapters && (
        <button className="pn-btn" disabled={completing} onClick={() => void handleComplete()} style={{ marginTop: 8 }}>
          {completing && <Loader2 size={12} className="animate-spin" />} 懒懒补全章纲
        </button>
      )}
      <div className="bp-flow-row" ref={trackRef}>
        {chapters.map((c, i) => {
          const num = c.number ?? 0;
          const done = num < ch;
          const isCur = num === ch;
          const sel = preview?.number === num;
          const volName = volOf[num];
          const prevVol = i > 0 ? volOf[chapters[i - 1].number!] : undefined;
          return (
            <div className="bp-flow-step" key={num}>
              {volName && volName !== prevVol && <div className="bp-flow-vol-divider">{volName}</div>}
              {i > 0 && <div className="bp-flow-arrow" />}
              <div className={`bp-flow-box ${isCur ? 'cur' : done ? 'done' : 'future'}`} ref={isCur ? curRef : undefined} onClick={() => void pick(c)} title={`第${num}章 ${c.name}`}>
                <div className="num">CHAPTER {String(num).padStart(2, '0')}</div>
                <div className="name">{c.name}</div>
                <div className="sum">{c.summary || '暂无本章概要'}</div>
                <span className="tag">{isCur ? '● 当前' : done ? '✓ 已写' : '○ 未写'}</span>
                {sel && <span className="sel-mark">◆</span>}
              </div>
            </div>
          );
        })}
      </div>
      <div className="bp-flow-nav">
        {/* 目标写满就不再往超写方向引（QA 132 十章写满仍推「写第 11 章」，2026-09-27 验收抓到）：
            未声明目标或未写满才给 CTA；写满后改为明示，续写与否交作者决定 */}
        {onGoChapter && !(cap > 0 && ch >= cap) && (
          <button className="pn-btn primary" onClick={() => { onGoChapter(ch + 1); onClose?.(); }}>去写作页写第 {ch + 1} 章</button>
        )}
        {onGoChapter && cap > 0 && ch >= cap && (
          <span className="bp-flow-hint">{`已写满目标 ${cap} 章，是否续写由你决定`}</span>
        )}
      </div>
      {preview && (
        <div className="bp-brief">
          <div className="bp-brief-head">
            <BookMarked size={14} />
            <span className="bp-brief-title">第 {preview.number} 章 · {preview.name}</span>
            <span className="bp-brief-sub">这章要讲什么</span>
            <button className="bp-brief-close" onClick={() => { setPreview(null); setAnchors(null); }}>
              <X size={13} />
            </button>
          </div>
          <div className="bp-brief-body">
            {loadingAnchor ? (
              <div className="bp-brief-loading"><Loader2 size={14} className="animate-spin" /> 正在构思本章故事…</div>
            ) : editing ? (
              <div className="bp-brief-edit">
                <textarea value={editText} onChange={(e) => setEditText(e.target.value)} rows={5} maxLength={600} />
                <div className="bp-brief-edit-actions">
                  <button className="btn" disabled={savingStory} onClick={() => { setEditing(false); setEditText(anchors ?? ''); }}>取消</button>
                  <button className="btn primary" disabled={savingStory || !editText.trim()} onClick={() => void handleSaveStory()}>
                    {savingStory ? <Loader2 size={13} className="animate-spin" /> : null} 保存
                  </button>
                </div>
              </div>
            ) : editingCard ? (
              <div className="bp-brief-edit">
                <div className="bp-card-grid">
                  <label className="bp-card-cell">
                    <div className="bp-card-label">本章定位</div>
                    <input className="bp-card-input" value={cardDraft.role} placeholder="如：开局立悬念 / 冲突升级"
                      onChange={(e) => setCardDraft((d) => ({ ...d, role: e.target.value }))} />
                  </label>
                  <label className="bp-card-cell">
                    <div className="bp-card-label">主视角</div>
                    <input className="bp-card-input" value={cardDraft.pov_character} placeholder="角色名"
                      onChange={(e) => setCardDraft((d) => ({ ...d, pov_character: e.target.value }))} />
                  </label>
                  <label className="bp-card-cell">
                    <div className="bp-card-label">开始状态</div>
                    <input className="bp-card-input" value={cardDraft.start_state} placeholder="本章开始时的处境或认知"
                      onChange={(e) => setCardDraft((d) => ({ ...d, start_state: e.target.value }))} />
                  </label>
                  <label className="bp-card-cell">
                    <div className="bp-card-label">结尾状态</div>
                    <input className="bp-card-input" value={cardDraft.end_state} placeholder="本章结束后的变化"
                      onChange={(e) => setCardDraft((d) => ({ ...d, end_state: e.target.value }))} />
                  </label>
                  <label className="bp-card-cell full">
                    <div className="bp-card-label">核心作用</div>
                    <input className="bp-card-input" value={cardDraft.purpose} placeholder="本章要完成的叙事作用"
                      onChange={(e) => setCardDraft((d) => ({ ...d, purpose: e.target.value }))} />
                  </label>
                  <label className="bp-card-cell full">
                    <div className="bp-card-label">关键事件（每行一条）</div>
                    <textarea className="bp-card-textarea" rows={3} value={keyEventsText} placeholder="按发生顺序列出 2~4 个具体事件"
                      onChange={(e) => setKeyEventsText(e.target.value)} />
                  </label>
                  <label className="bp-card-cell full bp-card-avoid">
                    <div className="bp-card-label">本章避让（防剧透 / 防重复，每行一条）</div>
                    <textarea className="bp-card-textarea" rows={2} value={mustAvoidText} placeholder="勿提前揭晓的后章真相或前文已完成事件"
                      onChange={(e) => setMustAvoidText(e.target.value)} />
                  </label>
                  <label className="bp-card-cell full">
                    <div className="bp-card-label">结尾悬念 / 落点</div>
                    <input className="bp-card-input" value={cardDraft.suspense_hook} placeholder="章末收束或钩子"
                      onChange={(e) => setCardDraft((d) => ({ ...d, suspense_hook: e.target.value }))} />
                  </label>
                </div>
                <div className="bp-brief-edit-actions">
                  <button className="btn" disabled={savingCard} onClick={() => setEditingCard(false)}>取消</button>
                  <button className="btn primary" disabled={savingCard} onClick={() => void handleSaveCard()}>
                    {savingCard ? <Loader2 size={13} className="animate-spin" /> : null} 保存设计卡
                  </button>
                </div>
              </div>
            ) : (
              <>
                <p className="bp-brief-story">{anchors ?? '暂无本章故事'}</p>
                {(() => {
                  const card = cardFromChapter(preview);
                  return (
                    <div className="bp-card-grid">
                      <div className="bp-card-cell">
                        <div className="bp-card-label">定位 · 主视角</div>
                        <div className={`bp-card-val${!card.role && !card.pov_character ? ' empty' : ''}`}>
                          {[card.role, card.pov_character ? `${card.pov_character}视角` : ''].filter(Boolean).join(' · ') || '待补全'}
                        </div>
                      </div>
                      <div className="bp-card-cell">
                        <div className="bp-card-label">状态变化</div>
                        <div className={`bp-card-val${!card.start_state && !card.end_state ? ' empty' : ''}`}>
                          {card.start_state || card.end_state ? `${card.start_state || '接前文'} → ${card.end_state || '待落点'}` : '待补全'}
                        </div>
                      </div>
                      {card.purpose && (
                        <div className="bp-card-cell full">
                          <div className="bp-card-label">核心作用</div>
                          <div className="bp-card-val">{card.purpose}</div>
                        </div>
                      )}
                      {card.key_events.length > 0 && (
                        <div className="bp-card-cell full">
                          <div className="bp-card-label">关键事件</div>
                          <ul className="bp-card-list">
                            {card.key_events.map((ev, idx) => <li key={idx}>{ev}</li>)}
                          </ul>
                        </div>
                      )}
                      {card.must_avoid.length > 0 && (
                        <div className="bp-card-cell full bp-card-avoid">
                          <div className="bp-card-label">本章避让（防剧透 / 防重复）</div>
                          <ul className="bp-card-list">
                            {card.must_avoid.map((ev, idx) => <li key={idx}>{ev}</li>)}
                          </ul>
                        </div>
                      )}
                      {card.suspense_hook && (
                        <div className="bp-card-cell full">
                          <div className="bp-card-label">结尾悬念 / 落点</div>
                          <div className="bp-card-val">{card.suspense_hook}</div>
                        </div>
                      )}
                    </div>
                  );
                })()}
                <div className="bp-brief-actions">
                  <button className="bp-brief-edit-btn" disabled={fillingCard} onClick={() => void handleFillCard()}>
                    {fillingCard ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />} AI 补全空字段
                  </button>
                  <button className="bp-brief-edit-btn" onClick={openCardEditor}>
                    <Pencil size={12} /> 编辑设计卡
                  </button>
                  <button className="bp-brief-edit-btn" onClick={() => void handleRegenerate()}>
                    <RotateCcw size={12} /> 重写故事概要
                  </button>
                  <button className="bp-brief-edit-btn" onClick={() => { setEditText(anchors ?? ''); setEditing(true); }}>
                    <Pencil size={12} /> 改写
                  </button>
                  <button className="bp-brief-edit-btn primary" onClick={handleBringToOutline}>
                    <ListOrdered size={12} /> 带去生成短细纲
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function ActsCard({ bp, ch, ops }: { bp: Blueprint; ch: number; ops: React.ReactNode }) {
  const acts = bp.acts ?? [];
  return (
    <div>
      <CardHead title="篇纲 · 长线规划" note="卷 → 章 · 当前/已写/未来" legend={
        <><span><span className="lg-dot done" />已写</span><span><span className="lg-dot future" />当前</span></>
      } actions={ops} />
      {acts.length === 0 ? <div className="empty">暂无篇纲</div> : (
        <div style={{ overflowX: 'auto' }}>
          <table className="plan-table">
            <thead>
              <tr><th>卷</th><th>场域与核心命题</th><th>主要对手</th><th>主角代价</th><th>卷末爆点与入口</th></tr>
            </thead>
            <tbody>
              {acts.map((act, i) => {
                const range = act.range ?? [0, 0];
                const isCurrent = act.name === bp.progress?.current_act || (ch >= range[0] && ch <= range[1]);
                const isDone = !isCurrent && range[1] > 0 && ch >= range[1];
                return (
                  <tr key={i} style={{ background: isCurrent ? 'var(--c-brand-faint)' : undefined }}>
                    <td>
                      <span className="vol-name">{act.name}</span>
                      <span className={`badge ${isCurrent ? 'badge-cur' : isDone ? 'badge-done' : 'badge-future'}`} style={{ marginLeft: 6 }}>
                        {isCurrent ? '当前' : isDone ? '已写' : '未来'}
                      </span>
                    </td>
                    <td className="vol-theme">{act.theme || act.line || '—'}</td>
                    <td>{act.opponents || '—'}</td>
                    <td>{act.cost || '—'}</td>
                    <td className="climax">{act.climax || '—'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function BeatsCard({ bp, ops }: { bp: Blueprint; ops: React.ReactNode }) {
  const beats = bp.beats ?? [];
  return (
    <div>
      <CardHead title="节拍" note="情绪节拍表 · 卷级 · 写章锚点" actions={ops} />
      {beats.length === 0 ? <div className="empty">暂无节拍表 · 粘贴「情绪节拍表」材料自动解析</div> : (
        beats.map((beat, bi) => (
          <div key={bi} style={{ marginBottom: 16 }}>
            <div className="vol-name" style={{ marginBottom: 8 }}>{beat.volume}</div>
            <div style={{ overflowX: 'auto' }}>
              <table className="beat-table">
                <thead>
                  <tr><th>章节段</th><th>强度</th><th>主情绪</th><th>价值转折</th><th>代价与信息变化</th></tr>
                </thead>
                <tbody>
                  {(beat.segments ?? []).map((s, si) => (
                    <tr key={si}>
                      <td><span className="beat-stage">{s.range}</span></td>
                      <td className="intensity">{s.start} → {s.end}</td>
                      <td>{s.emotion}</td>
                      <td>{s.turn}</td>
                      <td>{s.cost}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(beat as { sensory?: string[] }).sensory?.length ? (
              <div className="sensory" style={{ marginTop: 10 }}>
                <div className="label">感官锚点</div>
                {(beat as { sensory: string[] }).sensory.map((it, i) => <div key={i} className="item">{it}</div>)}
              </div>
            ) : null}
          </div>
        ))
      )}
    </div>
  );
}

function ForeshadowingCard({ bp, bible, ops }: { bp: Blueprint; bible: StoryBible | null; ops: React.ReactNode }) {
  const fs = bp.foreshadowing ?? [];
  const contract = bible?.creation_contract;
  const characterNames = new globalThis.Map(
    (contract?.characters ?? []).map((character) => [
      String(character.character_id || ''),
      character.name || '',
    ]),
  );
  const statusLabel = (status?: string) => {
    if (status === 'resolved') return '已收';
    if (status === 'live' || status === 'active') return '已埋';
    if (status === 'dormant') return '休眠';
    if (status === 'dropped') return '已弃';
    return '计划';
  };
  return (
    <div>
      <CardHead title="伏笔账本" note="埋设 → 计划回收 · 按章埋收" actions={ops} />
      {fs.length === 0 ? <div className="empty">暂无伏笔 · 材料解析自动整理</div> : (
        <div className="fs-table">
          <div className="fs-row head"><span>状态</span><span>伏笔</span><span>埋设</span><span>回收</span><span>作用</span></div>
          {fs.map((f, i) => (
            <div key={i} className="fs-row">
              <span className={`fs-status ${f.status === 'resolved' ? '' : f.status === 'live' || f.status === 'active' ? 'fs-live' : 'fs-pending'}`}>
                {statusLabel(f.status)}
              </span>
              <span className="fs-seed">
                {f.seed}
                {(f.scope || f.owner || f.owner_character_id) && (
                  <small>
                    {f.scope ? `范围 ${f.scope}` : ''}
                    {f.owner_character_id ? ` · ${characterNames.get(f.owner_character_id) || f.owner || '关联角色'}` : f.owner ? ` · ${f.owner}` : ''}
                  </small>
                )}
              </span>
              <span className="fs-ch">{f.setup_chapter ? `第${f.setup_chapter}章` : '—'}</span>
              <span className="fs-ch">{f.payoff_chapter ? `第${f.payoff_chapter}章` : '—'}</span>
              <span className="fs-plan">
                {f.payoff ?? ''}
                {f.echo_chapters?.length ? <small>回声：第{f.echo_chapters.join('、')}章</small> : null}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
