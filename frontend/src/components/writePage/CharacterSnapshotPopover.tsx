/**
 * 角色现状快照弹层：在编辑器选中角色名（通过选区气泡「查状态」触发）后弹出。
 *
 * 回答连载作者最高频的问题："这个角色上次什么状态来着？"
 * - 最后一次出场章节 + 出场上下文（原文摘录）
 * - 关系网（与谁、什么关系）
 * - 关键事件
 * - 相关未回收伏笔
 *
 * 数据源：GET /api/stories/{id}/character-snapshot?name=xxx（图谱检索，不消耗 LLM）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, UserRound, X } from 'lucide-react';
import { getCharacterSnapshot, type CharacterSnapshot } from '../../lib/api/stories';

interface Props {
  storyId: number;
  name: string;
  onClose: () => void;
  chapterNumber?: number | null;
}

export default function CharacterSnapshotPopover({ storyId, name, onClose, chapterNumber }: Props) {
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<CharacterSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(async () => {
    const token = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const snap = await getCharacterSnapshot(storyId, name, chapterNumber);
      if (token !== requestRef.current) return;
      setData(snap);
    } catch (e: unknown) {
      if (token === requestRef.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (token === requestRef.current) setLoading(false);
    }
  }, [storyId, name, chapterNumber]);

  useEffect(() => {
    void load();
    return () => { requestRef.current += 1; };
  }, [load]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 backdrop-blur-[2px] p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="animate-message-in flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl border border-stone-200"
      >
        {/* 头部 */}
        <div className="flex shrink-0 items-center justify-between px-4 py-3 border-b border-stone-100 bg-white">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-emerald-100 text-emerald-600">
              <UserRound size={15} />
            </span>
            <div>
              <div className="text-sm font-bold text-stone-900">{name}</div>
              <div className="text-[10px] text-stone-400">{chapterNumber ? `截至第 ${chapterNumber} 章的角色快照` : '角色现状快照'}</div>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-600 transition"
          >
            <X size={16} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 space-y-3">
          {loading && (
            <div className="flex flex-col items-center justify-center py-8 text-stone-400">
              <Loader2 size={18} className="mb-2 animate-spin text-emerald-500" />
              <div className="text-xs">正在查作品记忆…</div>
            </div>
          )}

          {error && !loading && (
            <div className="rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-800">
              查询失败：{error}
            </div>
          )}

          {data && !loading && (
            <>
              {(data.author_current_state || data.author_settings?.length) && <section>
                <div className="mb-1 text-[11px] font-semibold text-stone-600">作者纠正与固定设定</div>
                {data.author_current_state && <p className="text-[12px] leading-5 text-stone-700">本章纠正：{data.author_current_state}</p>}
                {data.author_settings?.map((setting, index) => <p key={index} className="text-[12px] leading-5 text-stone-700">永久设定：{setting}</p>)}
              </section>}
              {/* 最后一次出场 */}
              <section>
                <div className="text-[10px] font-semibold text-stone-400 uppercase tracking-wide mb-1">
                  最后一次出场
                </div>
                {data.last_chapter ? (
                  <>
                    <div className="text-xs font-medium text-emerald-700 mb-1">
                      第 {data.last_chapter} 章
                    </div>
                    {data.last_appearance && (
                      <div className="text-[11px] text-stone-600 leading-relaxed bg-stone-50 rounded-lg px-2.5 py-2">
                        {data.last_appearance}
                      </div>
                    )}
                  </>
                ) : (
                  <div className="text-xs text-stone-400">作品记忆中暂无出场记录</div>
                )}
              </section>

              {/* 关系网 */}
              <section>
                <div className="text-[10px] font-semibold text-stone-400 uppercase tracking-wide mb-1">
                  关系
                </div>
                {data.relationships.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {data.relationships.slice(0, 6).map((r, i) => (
                      <span
                        key={i}
                        className="inline-flex items-center rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[10px] text-emerald-700"
                      >
                        {r.target_name || '?'}
                        {r.fact ? ` · ${r.fact.slice(0, 24)}` : ''}
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="text-xs text-stone-400">暂无关系数据</div>
                )}
              </section>

              {/* 关键事件 */}
              <section>
                <div className="text-[10px] font-semibold text-stone-400 uppercase tracking-wide mb-1">
                  关键事件
                </div>
                {data.key_events.length > 0 ? (
                  <ul className="space-y-1">
                    {data.key_events.map((e, i) => (
                      <li key={i} className="text-[11px] text-stone-600 leading-snug flex gap-1.5">
                        <span className="text-emerald-400 shrink-0">·</span>
                        {e}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-xs text-stone-400">暂无事件记录</div>
                )}
              </section>

              {/* 相关伏笔 */}
              <section>
                <div className="text-[10px] font-semibold text-stone-400 uppercase tracking-wide mb-1">
                  相关伏笔
                </div>
                {data.pending_foreshadowing.length > 0 ? (
                  <ul className="space-y-1">
                    {data.pending_foreshadowing.map((f, i) => (
                      <li key={i} className="text-[11px] text-amber-700 leading-snug flex gap-1.5">
                        <span className="text-amber-400 shrink-0">◆</span>
                        {f}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-xs text-stone-400">暂无相关伏笔</div>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
