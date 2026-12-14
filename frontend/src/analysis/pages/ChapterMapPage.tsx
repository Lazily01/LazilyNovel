/**
 * 大纲 Tab：真正的全书大纲（规划结构 + 写作进度对照）。
 *
 * - 卷级卡：卷目标/主要对手/卷末高潮（来自情绪节拍表「## 第X卷」段）
 * - 章级行：章名/定位/状态（已写✓字数 或 未写）
 * - 点开一章：本章节拍（核心事件/情绪起止/章末钩子）+ 本章伏笔（埋/收）+「去写」
 */
import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { BookOpen, Check, ChevronDown, ChevronRight, Clapperboard, Flag, Loader2, PenLine } from 'lucide-react';
import { toast } from 'sonner';
import { extractChapterScenesLLM, fetchChapterScenes } from '../api/client';
import type { Scene } from '../api/types';
import { SceneCard, SCENE_BORDER_COLORS } from '../components/shared/ScenePanel';
import AppModal from '../../components/shared/AppModal';
import { getOutline, type OutlineNode } from '../../lib/api/outlines';
import { listChapters, type Chapter } from '../../lib/api/chapters';
import { goWriteChapter } from '../lib/mainBridge';
import { usePlanningAssets } from '../lib/planningAssets';
import { cn } from '@/lib/utils';

interface ChapterBeat {
  lines: string[]; // 核心事件/情绪/钩子等原始行
}

interface VolumeBeat {
  lines: string[];
}

const CN_NUM: Record<string, number> = {
  一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
};

function cnToInt(s: string): number | null {
  if (/^\d+$/.test(s)) return Number(s);
  if (!s) return null;
  if (s === '十') return 10;
  if (s.length === 1) return CN_NUM[s] ?? null;
  if (s.startsWith('十')) return 10 + (CN_NUM[s[1]] ?? 0);
  if (s.includes('十')) {
    const [tens, ones] = s.split('十');
    return (CN_NUM[tens] ?? 1) * 10 + (CN_NUM[ones] ?? 0);
  }
  return null;
}

/** 解析节拍表文档：卷级节拍 + 章级节拍 */
function parseBeatsDoc(beats: string): { vols: Map<number, VolumeBeat>; chs: Map<number, ChapterBeat> } {
  const vols = new Map<number, VolumeBeat>();
  const chs = new Map<number, ChapterBeat>();
  if (!beats) return { vols, chs };
  const lines = beats.split('\n');
  let curVol: number | null = null;
  let curCh: number | null = null;
  for (const raw of lines) {
    const line = raw.trim();
    const vm = line.match(/^##\s*第\s*([一二三四五六七八九十\d]+)\s*卷/);
    if (vm) {
      const n = cnToInt(vm[1]);
      if (n != null) {
        curVol = n;
        curCh = null;
        if (!vols.has(n)) vols.set(n, { lines: [] });
        continue;
      }
    }
    const cm = line.match(/^##\s*第\s*(\d+)\s*章/);
    if (cm) {
      const n = Number(cm[1]);
      curCh = n;
      curVol = null;
      if (!chs.has(n)) chs.set(n, { lines: [] });
      continue;
    }
    if (line.startsWith('## ') || line.startsWith('# ')) {
      curVol = null;
      curCh = null;
      continue;
    }
    if (!line || line.startsWith('>') || line.startsWith('|')) continue;
    if (curCh != null && chs.has(curCh)) {
      if (line.startsWith('- ')) chs.get(curCh)!.lines.push(line.slice(2).trim());
    } else if (curVol != null && vols.has(curVol)) {
      if (line.startsWith('- ')) vols.get(curVol)!.lines.push(line.slice(2).trim());
    }
  }
  return { vols, chs };
}

interface GroupedChapter {
  chapter: Chapter;
  number: number;
  cleanName: string;
  position: string;
  written: boolean;
  words: number;
  beat: ChapterBeat | undefined;
  foreshadowIn: string[]; // 本章埋设
  foreshadowOut: string[]; // 本章回收
}

interface VolumeGroup {
  key: string;
  title: string;
  volNumber: number | null;
  beat: VolumeBeat | undefined;
  items: GroupedChapter[];
}

function stripChapterPrefix(raw: string): string {
  return raw.replace(/^第\s*[一二三四五六七八九十百千0-9０-９]+\s*章\s*/, '').trim() || raw;
}

export default function ChapterMapPage() {
  const { novelId } = useParams<{ novelId: string }>();
  const storyId = Number(novelId);

  const [nodes, setNodes] = useState<OutlineNode[]>([]);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedVols, setExpandedVols] = useState<Set<string>>(new Set());
  const [expandedChs, setExpandedChs] = useState<Set<number>>(new Set());
  const [sceneChapter, setSceneChapter] = useState<{ number: number; title: string } | null>(null);
  const [chapterScenes, setChapterScenes] = useState<Scene[]>([]);
  const [sceneSource, setSceneSource] = useState<'llm' | 'rule' | null>(null);
  const [scenesLoading, setScenesLoading] = useState(false);
  const [refiningScenes, setRefiningScenes] = useState(false);

  const openChapterScenes = (num: number, title: string) => {
    setSceneChapter({ number: num, title });
    setChapterScenes([]);
    setSceneSource(null);
    setScenesLoading(true);
    fetchChapterScenes(novelId ?? String(storyId), num)
      .then((res) => {
        setChapterScenes(res.scenes ?? []);
        setSceneSource(res.source ?? 'rule');
      })
      .catch(() => {
        setChapterScenes([]);
      })
      .finally(() => setScenesLoading(false));
  };

  const refineChapterScenes = async () => {
    if (!sceneChapter || refiningScenes) return;
    setRefiningScenes(true);
    try {
      const res = await extractChapterScenesLLM(novelId ?? String(storyId), sceneChapter.number);
      setChapterScenes(res.scenes ?? []);
      setSceneSource('llm');
      toast.success(`已精修第 ${sceneChapter.number} 章：${res.scene_count} 个场景`);
    } catch {
      toast.error('AI 精修失败，请稍后重试');
    } finally {
      setRefiningScenes(false);
    }
  };

  const { bible, docs } = usePlanningAssets(novelId);

  useEffect(() => {
    if (!storyId) return;
    let cancelled = false;
    setLoading(true);
    Promise.all([getOutline(storyId), listChapters(storyId, { withContent: false })])
      .then(([o, chs]) => {
        if (cancelled) return;
        setNodes(o.nodes ?? []);
        setChapters(chs);
        setExpandedVols(new Set((o.nodes ?? []).filter((n) => n.parentId == null).map((n) => n.id)));
      })
      .catch(() => {
        if (!cancelled) {
          setNodes([]);
          setChapters([]);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [storyId]);

  const beatData = useMemo(() => parseBeatsDoc(docs.beats ?? ''), [docs.beats]);

  const foreshadowByChapter = useMemo(() => {
    const into = new Map<number, string[]>();
    const out = new Map<number, string[]>();
    for (const f of bible?.foreshadowing_plan ?? []) {
      const seed = f.seed || '';
      if (!seed) continue;
      if (f.setup_chapter) {
        const arr = into.get(f.setup_chapter) ?? [];
        arr.push(seed);
        into.set(f.setup_chapter, arr);
      }
      if (f.payoff_chapter) {
        const arr = out.get(f.payoff_chapter) ?? [];
        arr.push(`${seed} → ${f.payoff ?? ''}`);
        out.set(f.payoff_chapter, arr);
      }
    }
    return { into, out };
  }, [bible]);

  const volumes = useMemo<VolumeGroup[]>(() => {
    const children = new Map<string | null, OutlineNode[]>();
    for (const n of nodes) {
      const key = n.parentId;
      if (!children.has(key)) children.set(key, []);
      children.get(key)!.push(n);
    }
    for (const group of children.values()) {
      group.sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
    }
    const groups: VolumeGroup[] = [];
    let rootGroup: VolumeGroup | null = null;
    let idx = 0;
    let volNum = 0;
    const walk = (pid: string | null, curGroup: VolumeGroup | null) => {
      for (const n of children.get(pid) ?? []) {
        const text = (n.text || '').trim();
        if (!text) continue;
        if (children.has(n.id)) {
          volNum += 1;
          const g: VolumeGroup = {
            key: n.id,
            title: text.slice(0, 60),
            volNumber: volNum,
            beat: beatData.vols.get(volNum),
            items: [],
          };
          groups.push(g);
          walk(n.id, g);
        } else {
          idx += 1;
          const ch = chapters.find((c) => c.chapter_number === idx);
          const rawName = text.split(/[:：]/)[0] || '';
          const cleanName = stripChapterPrefix(rawName) || ch?.title || `第${idx}章`;
          const position = text.split(/[:：]/).slice(1).join('：').trim();
          const words = ch?.word_count ?? 0;
          const written = words > 0;
          let target = curGroup;
          if (!target) {
            if (!rootGroup) {
              rootGroup = { key: '__root__', title: '章节', volNumber: null, beat: undefined, items: [] };
              groups.push(rootGroup);
            }
            target = rootGroup;
          }
          target.items.push({
            chapter: ch ?? ({} as Chapter),
            number: idx,
            cleanName,
            position,
            written,
            words,
            beat: beatData.chs.get(idx),
            foreshadowIn: foreshadowByChapter.into.get(idx) ?? [],
            foreshadowOut: foreshadowByChapter.out.get(idx) ?? [],
          });
        }
      }
    };
    walk(null, null);
    if (groups.length === 0 && chapters.length > 0) {
      const g: VolumeGroup = { key: '__fallback__', title: '章节', volNumber: null, beat: undefined, items: [] };
      chapters.forEach((c) => {
        const words = c.word_count ?? 0;
        const written = words > 0;
        g.items.push({
          chapter: c,
          number: c.chapter_number,
          cleanName: c.title || `第${c.chapter_number}章`,
          position: '',
          written,
          words,
          beat: beatData.chs.get(c.chapter_number),
          foreshadowIn: foreshadowByChapter.into.get(c.chapter_number) ?? [],
          foreshadowOut: foreshadowByChapter.out.get(c.chapter_number) ?? [],
        });
      });
      groups.push(g);
    }
    return groups;
  }, [nodes, chapters, beatData, foreshadowByChapter]);

  const writtenCount = chapters.filter((c) => (c.word_count ?? 0) > 0).length;
  const total = chapters.length;
  const pct = total ? Math.round((writtenCount / total) * 100) : 0;
  const latestWritten = useMemo(() => {
    const written = chapters.filter((c) => (c.word_count ?? 0) > 0);
    return written.length
      ? written.reduce((a, b) => (a.chapter_number > b.chapter_number ? a : b))
      : null;
  }, [chapters]);

  const toggleCh = (n: number) =>
    setExpandedChs((prev) => {
      const next = new Set(prev);
      if (next.has(n)) next.delete(n);
      else next.add(n);
      return next;
    });

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-4xl px-6 sm:px-8 py-6">
        {/* 页头 */}
        <div className="flex items-end justify-between gap-4">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[var(--c-brand)]">
              设定集 · 作品大纲
            </div>
            <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-stone-900">作品大纲</h1>
            <p className="mt-1.5 max-w-lg text-[13px] leading-relaxed text-stone-500">
              全书写作地图：卷目标、每章节拍（核心事件/情绪/钩子）与伏笔埋收，对照实际进度。
            </p>
          </div>
          <div className="shrink-0 text-right">
            <div className="font-display text-3xl font-bold tabular-nums text-stone-900">
              {writtenCount}
              <span className="text-lg text-stone-400">/{total}</span>
            </div>
            <div className="text-[11px] uppercase tracking-wider text-stone-400">已写章节</div>
          </div>
        </div>

        {/* 进度条 */}
        <div className="mt-4">
          <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
            <div
              className="h-full rounded-full bg-[var(--c-brand)] transition-all duration-500"
              style={{ width: `${pct}%` }}
            />
          </div>
          <div className="mt-1.5 text-[11px] text-stone-400">
            {pct}%
            {latestWritten && (
              <span className="ml-3">
                最近更新：第{latestWritten.chapter_number}章《{latestWritten.title ?? ''}》
              </span>
            )}
          </div>
        </div>

        {/* 卷章树 */}
        {loading ? (
          <div className="flex flex-col items-center justify-center gap-3 py-20 text-stone-400">
            <Loader2 size={20} className="animate-spin" />
            <span className="text-xs">正在翻开作品大纲…</span>
          </div>
        ) : volumes.length === 0 && chapters.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-20 text-stone-400">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-stone-100">
              <BookOpen size={22} strokeWidth={1.5} className="text-stone-300" />
            </div>
            <p className="text-xs">还没有作品大纲和章节</p>
          </div>
        ) : (
          <div className="mt-5 space-y-3">
            {volumes.map((vol) => {
              const open = expandedVols.has(vol.key);
              return (
                <div key={vol.key} className="overflow-hidden rounded-xl border border-stone-200/80 bg-[var(--c-surface)]">
                  <button
                    onClick={() =>
                      setExpandedVols((prev) => {
                        const next = new Set(prev);
                        if (next.has(vol.key)) next.delete(vol.key);
                        else next.add(vol.key);
                        return next;
                      })
                    }
                    className="flex w-full items-center gap-2 px-4 py-3 text-left transition hover:bg-stone-50"
                  >
                    {open ? (
                      <ChevronDown size={14} className="text-stone-400" />
                    ) : (
                      <ChevronRight size={14} className="text-stone-400" />
                    )}
                    <span className="font-display text-[14px] font-bold text-stone-900">{vol.title}</span>
                    <span className="ml-auto text-[11px] text-stone-400">
                      {vol.items.filter((i) => i.written).length}/{vol.items.length} 章
                    </span>
                  </button>
                  {/* 卷级节拍（卷目标/对手/高潮） */}
                  {open && vol.beat && vol.beat.lines.length > 0 && (
                    <div className="border-b border-stone-100 bg-amber-50/40 px-4 py-2.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-700">卷级节拍</div>
                      <ul className="mt-1 space-y-0.5">
                        {vol.beat.lines.slice(0, 4).map((l, i) => (
                          <li key={i} className="text-[11.5px] leading-relaxed text-stone-600">
                            {l}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {open && (
                    <ol className={cn(vol.beat && vol.beat.lines.length > 0 ? '' : 'border-t border-stone-100')}>
                      {vol.items.map((it) => {
                        const chOpen = expandedChs.has(it.number);
                        return (
                          <li key={it.number} className={cn('border-b border-stone-50 last:border-b-0', it.written && 'bg-emerald-50/20')}>
                            <div
                              className="flex cursor-pointer items-center gap-3 px-4 py-2.5 transition hover:bg-stone-50"
                              onClick={() => toggleCh(it.number)}
                            >
                              {chOpen ? (
                                <ChevronDown size={12} className="shrink-0 text-stone-400" />
                              ) : (
                                <ChevronRight size={12} className="shrink-0 text-stone-400" />
                              )}
                              <span
                                className={cn(
                                  'flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[11px] font-bold tabular-nums',
                                  it.written ? 'bg-emerald-500 text-white' : 'bg-stone-100 text-stone-400',
                                )}
                              >
                                {it.number}
                              </span>
                              <span className="min-w-0 flex-1">
                                <span className="block truncate text-[13px] font-medium text-stone-800">
                                  《{it.cleanName}》
                                </span>
                                {it.position && (
                                  <span className="block truncate text-[11px] text-stone-400">{it.position}</span>
                                )}
                              </span>
                              <span className="shrink-0 text-[11px]">
                                {it.written ? (
                                  <span className="inline-flex items-center gap-1 text-[var(--c-brand)]">
                                    <Check size={12} /> {it.words} 字
                                  </span>
                                ) : (
                                  <span className="text-stone-400">未写</span>
                                )}
                              </span>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openChapterScenes(it.number, it.cleanName);
                                }}
                                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                              >
                                <Clapperboard size={11} /> 场景 / AI精修
                              </button>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  goWriteChapter(storyId, it.number);
                                }}
                                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-1 text-[11px] text-[var(--c-text-soft)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                              >
                                <PenLine size={11} /> {it.written ? '去修改' : '去写'}
                              </button>
                            </div>
                            {/* 章节节拍 + 伏笔（点开可见） */}
                            {chOpen && (
                              <div className="space-y-2.5 border-t border-stone-100 px-4 py-3 pl-12">
                                {it.beat && it.beat.lines.length > 0 ? (
                                  <div>
                                    <div className="text-[11px] font-semibold uppercase tracking-wider text-stone-400">本章节拍</div>
                                    <ul className="mt-1 space-y-1">
                                      {it.beat.lines.slice(0, 6).map((l, i) => (
                                        <li key={i} className="text-[12px] leading-relaxed text-stone-600">
                                          {l}
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                ) : (
                                  <div className="text-[11px] text-stone-400">
                                    本章节拍尚未规划（写前会由 AI 现场规划）
                                  </div>
                                )}
                                {it.foreshadowIn.length > 0 && (
                                  <div>
                                    <div className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-amber-700">
                                      <Flag size={10} /> 本章埋设
                                    </div>
                                    <ul className="mt-1 space-y-0.5">
                                      {it.foreshadowIn.map((f, i) => (
                                        <li key={i} className="text-[11.5px] text-stone-600">
                                          「{f}」
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                )}
                                {it.foreshadowOut.length > 0 && (
                                  <div>
                                    <div className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-emerald-700">
                                      <Flag size={10} /> 本章回收
                                    </div>
                                    <ul className="mt-1 space-y-0.5">
                                      {it.foreshadowOut.map((f, i) => (
                                        <li key={i} className="text-[11.5px] text-stone-600">
                                          {f}
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                )}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {sceneChapter && (
        <AppModal
          variant="drawer"
          size="xl"
          title={`第 ${sceneChapter.number} 章 · 《${sceneChapter.title}》场景拆解`}
          description={
            sceneSource === 'llm'
              ? `共 ${chapterScenes.length} 个场景 · AI 精修版`
              : `共 ${chapterScenes.length} 个场景 · 规则版分段（按需可精修）`
          }
          onClose={() => setSceneChapter(null)}
          actions={
            <button
              type="button"
              onClick={refineChapterScenes}
              disabled={refiningScenes}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--c-brand)] bg-[var(--c-brand-faint)] px-3 text-xs font-medium text-[var(--c-brand-hover)] transition disabled:opacity-50"
            >
              {refiningScenes && <Loader2 size={12} className="animate-spin" />}
              {refiningScenes ? '精修中…' : 'AI 精修'}
            </button>
          }
        >
          <div className="space-y-3 p-6">
            {scenesLoading ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-[var(--c-text-mute)]">
                <Loader2 size={15} className="animate-spin" />
                正在拆分本章场景…
              </div>
            ) : chapterScenes.length === 0 ? (
              <p className="py-10 text-center text-xs text-[var(--c-text-mute)]">
                本章暂未识别出独立场景，可点右上「AI 精修」按原文重新划界。
              </p>
            ) : (
              chapterScenes.map((scene) => (
                <SceneCard
                  key={scene.index}
                  scene={scene}
                  active={false}
                  borderColor={SCENE_BORDER_COLORS[scene.index % SCENE_BORDER_COLORS.length]}
                  onClick={() => {}}
                />
              ))
            )}
          </div>
        </AppModal>
      )}
    </div>
  );
}
