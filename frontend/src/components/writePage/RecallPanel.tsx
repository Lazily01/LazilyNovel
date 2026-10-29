/**
 * 侧边栏「当前写作 · 相关记忆」区（A2）：
 * 光标所在段落相关的角色 / 伏笔 / 事实，静默出现在记忆 Tab 顶部。
 * 无结果且非加载中时折叠为不渲染（不打扰）。
 */
import { Link2, Loader2, Sparkles, UserRound, Zap } from 'lucide-react';
import type { RecallResult } from './useWritingRecall';

interface Props {
  recall: RecallResult | null;
  loading: boolean;
  onOpenCharacter: (name: string) => void;
  onOpenForeshadowing: () => void;
}

export default function RecallPanel({ recall, loading, onOpenCharacter, onOpenForeshadowing }: Props) {
  const hasContent =
    !!recall &&
    (recall.characters.length > 0 ||
      recall.foreshadowing.length > 0 ||
      recall.related_facts.length > 0);

  if (!hasContent && !loading) return null;

  return (
    <div className="rounded-2xl border border-emerald-200/70 bg-emerald-50/40 px-3.5 py-3">
      <div className="flex items-center gap-1.5 mb-2">
        <Sparkles size={11} className="text-emerald-600 shrink-0" />
        <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-700">
          当前写作 · 相关记忆
        </span>
        {loading && <Loader2 size={10} className="animate-spin ml-auto text-emerald-500" />}
      </div>

      {recall && !hasContent && (
        <p className="text-[11px] text-stone-400">暂无强相关记忆</p>
      )}

      {recall && recall.characters.length > 0 && (
        <div className="space-y-0.5">
          {recall.characters.map((c) => (
            <button
              key={c.name}
              onClick={() => onOpenCharacter(c.name)}
              className="flex w-full items-start gap-1.5 rounded-lg px-2 py-1.5 text-left transition hover:bg-white/70"
              title="查看角色现状"
            >
              <UserRound size={11} className="mt-0.5 shrink-0 text-stone-400" />
              <span className="min-w-0">
                <span className="block text-[11px] font-semibold text-stone-800">{c.name}</span>
                {c.summary && (
                  <span className="block text-[11px] text-stone-500 line-clamp-2">{c.summary}</span>
                )}
              </span>
            </button>
          ))}
        </div>
      )}

      {recall && recall.foreshadowing.length > 0 && (
        <div className="space-y-0.5 mt-1">
          {recall.foreshadowing.map((f) => (
            <button
              key={f.name}
              onClick={onOpenForeshadowing}
              className="flex w-full items-start gap-1.5 rounded-lg px-2 py-1.5 text-left transition hover:bg-white/70"
              title="查看伏笔追踪"
            >
              <Zap size={11} className="mt-0.5 shrink-0 text-amber-500" />
              <span className="min-w-0">
                <span className="block text-[11px] font-semibold text-stone-800">{f.name}</span>
                {f.summary && (
                  <span className="block text-[11px] text-stone-500 line-clamp-2">{f.summary}</span>
                )}
              </span>
            </button>
          ))}
        </div>
      )}

      {recall && recall.related_facts.length > 0 && (
        <div className="space-y-0.5 mt-1">
          {recall.related_facts.map((f, i) => (
            <div
              key={i}
              className="flex items-start gap-1.5 rounded-lg px-2 py-1 text-[11px] text-stone-500"
            >
              <Link2 size={11} className="mt-0.5 shrink-0 text-stone-400" />
              <span className="line-clamp-2">{f.fact}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
