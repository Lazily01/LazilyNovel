/**
 * 开写状态卡：作者打开章节时，在「分析」tab 内主动给出「写之前 30 秒该知道的全部」。
 *
 * - 最近章节：只显示标题+字数；摘要需用户点「生成摘要」后 LLM 生成（二次确认，成本透明）
 * - 本章在场角色：图谱角色名 × 正文匹配
 * - 待回收伏笔：标注已隔章节数（隔得越久越靠前）
 *
 * 默认折叠成一行（章节数/角色数/伏笔数），点开才展开详情——不抢面板空间。
 * 数据源：GET /api/chapters/{id}/writing-context；摘要走 POST .../summarize。
 */
import { useCallback, useEffect, useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight, Clock, Loader2, Sparkles, UserRound } from 'lucide-react';
import { toast } from 'sonner';
import {
  getWritingContext,
  summarizeRecentChapters,
  type WritingContext,
} from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterId: number | null;
  chapterTitle?: string;
  onGoSettings?: () => void;
}

function formatAge(age: number | null): string {
  if (age === null) return '';
  if (age <= 0) return '本章';
  return `已隔 ${age} 章`;
}

export default function WritingContextCard({ storyId, chapterId, chapterTitle, onGoSettings }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [summarizing, setSummarizing] = useState(false);
  const [data, setData] = useState<WritingContext | null>(null);
  const [error, setError] = useState(false);

  const load = useCallback(async () => {
    if (!chapterId) {
      setData(null);
      return;
    }
    setLoading(true);
    setError(false);
    try {
      const ctx = await getWritingContext(chapterId);
      setData(ctx);
    } catch {
      setError(true);
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [chapterId]);

  useEffect(() => {
    void load();
    // 切章时收起展开态，避免旧内容闪烁
    setExpanded(false);
  }, [load]);

  /** 用户点击「生成摘要」后才调用（二次确认，成本透明），已生成过则后端直接复用 */
  const handleSummarize = useCallback(async () => {
    if (!data || data.recent_chapters.length === 0 || summarizing) return;
    setSummarizing(true);
    try {
      const ids = await getRecentChapterIds(storyId, data);
      const result = await summarizeRecentChapters(data.chapter_id, ids);
      // 用返回的摘要更新本地状态
      setData((prev) => {
        if (!prev) return prev;
        const summaryByNum = new Map(result.summaries.map((s) => [s.chapter_number, s.summary]));
        return {
          ...prev,
          recent_chapters: prev.recent_chapters.map((c) => ({
            ...c,
            summary: summaryByNum.get(c.chapter_number) ?? c.summary,
          })),
        };
      });
      toast.success('摘要已生成');
    } catch (e: unknown) {
      toast.error('摘要生成失败', { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setSummarizing(false);
    }
  }, [data, summarizing, storyId]);

  const hasData = data && (data.recent_chapters.length > 0 || data.current_characters.length > 0 || data.pending_foreshadowing.length > 0);
  const allSummarized = data?.recent_chapters.every((c) => c.summary) ?? false;

  return (
    <div className="rounded-2xl border border-emerald-200/70 bg-gradient-to-br from-emerald-50/80 to-white mb-3 overflow-hidden">
      {/* 折叠头：一行摘要，点击展开/收起 */}
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="w-full flex items-center gap-2 px-3.5 py-2.5 text-left transition hover:bg-emerald-50/50"
      >
        <Sparkles size={13} className="shrink-0 text-emerald-500" />
        <span className="text-xs font-semibold text-emerald-900 shrink-0">开写状态</span>
        <span className="text-[10px] text-emerald-400 shrink-0">·</span>
        <span className="text-[10px] text-emerald-500 truncate flex-1">
          {loading
            ? '加载中…'
            : data
              ? `${data.recent_chapters.length}章 · ${data.current_characters.length}个角色 · ${data.pending_foreshadowing.length}个伏笔`
              : chapterTitle || ''}
        </span>
        {expanded ? (
          <ChevronDown size={13} className="shrink-0 text-emerald-400" />
        ) : (
          <ChevronRight size={13} className="shrink-0 text-emerald-400" />
        )}
      </button>

      {/* 展开详情 */}
      {expanded && (
        <div className="px-3.5 pb-3 space-y-2.5 border-t border-emerald-100/70 pt-2.5">
          {loading && (
            <div className="space-y-1.5">
              <div className="h-3 rounded bg-emerald-100/70 animate-pulse" />
              <div className="h-3 rounded bg-emerald-100/50 animate-pulse w-4/5" />
            </div>
          )}

          {!loading && error && !data && (
            <div className="text-[11px] text-emerald-600/70 leading-relaxed">
              还没同步作品记忆。
              {onGoSettings ? (
                <button onClick={onGoSettings} className="ml-1 text-emerald-600 font-medium hover:underline">
                  去同步 →
                </button>
              ) : null}
            </div>
          )}

          {!loading && hasData && data && (
            <div className="space-y-2.5">
              {/* 最近章节：标题+字数；摘要按需生成 */}
              {data.recent_chapters.length > 0 && (
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <div className="flex items-center gap-1 text-[10px] font-medium text-emerald-500">
                      <BookOpen size={10} /> 最近章节
                    </div>
                    {!allSummarized && data.recent_chapters.length > 0 && (
                      <button
                        type="button"
                        onClick={handleSummarize}
                        disabled={summarizing}
                        className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-600 hover:text-emerald-800 disabled:opacity-50 transition"
                      >
                        {summarizing ? <Loader2 size={10} className="animate-spin" /> : <Sparkles size={10} />}
                        {summarizing ? '生成中…' : '生成摘要'}
                      </button>
                    )}
                  </div>
                  {data.recent_chapters.map((c) => (
                    <div key={c.chapter_number} className="mb-1.5 last:mb-0">
                      <div className="text-[10px] font-semibold text-stone-600">
                        {c.title}
                        {c.word_count > 0 && (
                          <span className="ml-1.5 font-normal text-stone-400">{(c.word_count / 1000).toFixed(1)}k字</span>
                        )}
                      </div>
                      {c.summary ? (
                        <div className="text-[11px] text-stone-500 leading-snug">{c.summary}</div>
                      ) : (
                        <div className="text-[10px] text-stone-300">点「生成摘要」查看本章发生了什么</div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {/* 在场角色 */}
              {data.current_characters.length > 0 && (
                <div>
                  <div className="flex items-center gap-1 text-[10px] font-medium text-emerald-500 mb-1">
                    <UserRound size={10} /> 本章在场
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {data.current_characters.map((c) => (
                      <span
                        key={c.name}
                        className="inline-flex items-center rounded-full bg-emerald-100/80 px-2 py-0.5 text-[10px] font-medium text-emerald-700"
                      >
                        {c.name}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* 待回收伏笔 */}
              {data.pending_foreshadowing.length > 0 && (
                <div>
                  <div className="flex items-center gap-1 text-[10px] font-medium text-emerald-500 mb-1">
                    <Clock size={10} /> 待回收伏笔
                  </div>
                  <div className="space-y-1">
                    {data.pending_foreshadowing.slice(0, 4).map((f) => (
                      <div
                        key={f.uuid || f.name}
                        className="flex items-start justify-between gap-2 rounded-lg bg-white/70 border border-emerald-100 px-2 py-1"
                      >
                        <span className="text-[11px] text-stone-600 leading-snug line-clamp-1 flex-1">
                          {f.name}
                          {f.summary ? `：${f.summary}` : ''}
                        </span>
                        {f.age_chapters !== null && (
                          <span
                            className={`shrink-0 text-[9px] font-semibold px-1.5 py-0.5 rounded-full ${
                              (f.age_chapters ?? 0) >= 30
                                ? 'bg-rose-100 text-rose-700'
                                : (f.age_chapters ?? 0) >= 10
                                  ? 'bg-amber-100 text-amber-700'
                                  : 'bg-emerald-100 text-emerald-700'
                            }`}
                          >
                            {formatAge(f.age_chapters)}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {!loading && !error && !hasData && (
            <div className="text-[11px] text-stone-400 leading-relaxed">
              同步作品记忆后，这里会显示最近章节、在场角色与待回收伏笔。
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** 取最近章节的 chapter_id 列表：用 story 的章节号→id 映射。 */
async function getRecentChapterIds(storyId: number, data: WritingContext): Promise<number[]> {
  const { listChapters } = await import('../../api');
  const chapters = await listChapters(storyId);
  const numToId = new Map(chapters.map((c) => [c.chapter_number, c.id]));
  return data.recent_chapters
    .map((c) => numToId.get(c.chapter_number))
    .filter((id): id is number => id != null);
}
