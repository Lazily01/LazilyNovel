/**
 * 伏笔追踪面板：单一伏笔管理入口。
 * 上：蓝图规划（作者埋收计划，BlueprintModal 同数据源）；
 * 下：AI 抽取（记忆图谱逐章发现 + 手动改状态）。
 * 状态互通：手动改状态会回写蓝图；蓝图标「已收」的抽取伏笔自动按已收呈现。
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, BookOpen, ChevronDown, ChevronUp, Pencil } from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import type { ForeshadowingTransition } from '../../lib/api/stories';
import { listForeshadowing, updateForeshadowingStatus } from '../../lib/api/stories';
import { getBlueprint, type BlueprintForeshadowing } from '../../lib/api/blueprint';
import { parseAttrs } from '../settings/helpers';

interface ForeshadowingItem {
  uuid: string;
  name: string;
  summary: string;
  labels: string[];
  attributes: Record<string, string>;
  transitions: ForeshadowingTransition[];
  latest_status: string;
}

interface Props {
  storyId: number;
}

const STATUS_META: Record<string, { label: string; color: string; bg: string }> = {
  pending:  { label: '已埋', color: 'text-amber-700', bg: 'bg-amber-50' },
  paid_off: { label: '已收', color: 'text-success-700', bg: 'bg-success-50' },
  dropped:  { label: '已弃', color: 'text-stone-500',  bg: 'bg-stone-100' },
};

const STATUS_OPTIONS = ['pending', 'paid_off', 'dropped'] as const;

export default function ForeshadowingPanel({ storyId }: Props) {
  const [items, setItems] = useState<ForeshadowingItem[]>([]);
  const [bpFs, setBpFs] = useState<BlueprintForeshadowing[]>([]);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [editingUuid, setEditingUuid] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [data, bp] = await Promise.all([
        listForeshadowing(storyId),
        getBlueprint(storyId).catch(() => null),
      ]);
      setItems((data.foreshadowing as ForeshadowingItem[]).map((item) => ({
        ...item,
        attributes: parseAttrs(item.attributes),
      })));
      setBpFs(bp?.blueprint?.foreshadowing ?? []);
    } catch (err) {
      toast.error('伏笔加载失败', { description: errorMessage(err, '请稍后重试') });
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => { load(); }, [load]);

  const handleStatusChange = async (uuid: string, newStatus: string) => {
    try {
      await updateForeshadowingStatus(storyId, uuid, newStatus);
      toast.success('状态已更新');
      setEditingUuid(null);
      // 刷新以获取最新转移日志
      setTimeout(load, 300);
    } catch (err) {
      toast.error('状态更新失败', { description: errorMessage(err, '请稍后重试') });
    }
  };

  const toggleExpand = (uuid: string) => {
    setExpanded(prev => {
      const next = new Set(prev);
      if (next.has(uuid)) next.delete(uuid);
      else next.add(uuid);
      return next;
    });
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12 text-stone-400">
        <Loader2 size={20} className="animate-spin" />
      </div>
    );
  }

  if (items.length === 0 && bpFs.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center text-stone-400 py-12">
        <BookOpen size={32} strokeWidth={1.2} />
        <p className="mt-2 text-sm">暂无伏笔数据</p>
        <p className="text-xs mt-1">同步作品记忆后自动整理</p>
        <button type="button" onClick={load} className="mt-3 text-xs text-[var(--c-brand)] hover:text-[var(--c-brand-hover)]">
          重新加载
        </button>
      </div>
    );
  }

  const pendingCount = items.filter(i => i.latest_status === 'pending').length;
  const paidOffCount = items.filter(i => i.latest_status === 'paid_off').length;
  const droppedCount = items.filter(i => i.latest_status === 'dropped').length;

  return (
    <div className="space-y-2">
      {/* 伏笔计划（作者埋收计划；状态与下方作品记忆抽取互通） */}
      {bpFs.length > 0 && (
        <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-brand-faint)] p-3">
          <p className="text-[11px] font-semibold text-stone-600">伏笔计划 · {bpFs.length} 条</p>
          <p className="mt-0.5 text-[11px] text-stone-400">作者埋收计划，手动状态会同步到这里</p>
          <div className="mt-2 max-h-64 space-y-1.5 overflow-y-auto">
            {bpFs.map((f, i) => (
              <div key={i} className="flex items-start gap-2">
                <span className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium ${
                  f.status === 'resolved'
                    ? 'bg-success-100 text-success-700'
                    : f.status === 'live' || f.status === 'active'
                      ? 'bg-amber-100 text-amber-700'
                      : 'bg-stone-100 text-stone-500'
                }`}>
                  {f.status === 'resolved' ? '已收' : f.status === 'live' || f.status === 'active' ? '已埋' : '计划'}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-stone-700">{f.seed}</span>
                  <span className="block truncate text-[11px] text-stone-400">
                    {f.setup_chapter ? `第${f.setup_chapter}章埋` : '埋设待定'}
                    {' · '}
                    {f.payoff_chapter ? `第${f.payoff_chapter}章收` : '回收待定'}
                    {f.payoff ? ` · ${f.payoff}` : ''}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* AI 抽取 */}
      {items.length > 0 && (
        <div className="flex items-center gap-3 text-[11px] text-stone-500 mb-1">
          <span>AI 抽取 · {items.length} 个</span>
          {pendingCount > 0 && <span className="text-amber-600">● {pendingCount} 待回收</span>}
          {paidOffCount > 0 && <span className="text-success-600">● {paidOffCount} 已回收</span>}
          {droppedCount > 0 && <span className="text-stone-400">● {droppedCount} 已废弃</span>}
          <button type="button" onClick={load} className="ml-auto text-xs text-[var(--c-brand)] hover:text-[var(--c-brand-hover)]">
            刷新
          </button>
        </div>
      )}

      {items.map((item) => {
        const meta = STATUS_META[item.latest_status] || STATUS_META.pending;
        const isExpanded = expanded.has(item.uuid);
        const isEditing = editingUuid === item.uuid;

        return (
          <div key={item.uuid} className="rounded-lg border border-stone-200 p-3 space-y-1.5">
            {/* 主行 */}
            <div className="flex items-start gap-2">
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-stone-800 truncate">{item.name}</p>
                {item.summary && (
                  <p className="text-xs text-stone-500 mt-0.5 line-clamp-2">{item.summary}</p>
                )}
              </div>

              {isEditing ? (
                <div className="flex items-center gap-1 shrink-0">
                  {STATUS_OPTIONS.map(s => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => handleStatusChange(item.uuid, s)}
                      className={`text-[11px] px-1.5 py-0.5 rounded ${
                        s === item.latest_status
                          ? 'ring-1 ring-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]'
                          : 'bg-stone-100 text-stone-500 hover:bg-stone-200'
                      }`}
                    >
                      {STATUS_META[s].label}
                    </button>
                  ))}
                  <button
                    type="button"
                    onClick={() => setEditingUuid(null)}
                    className="text-[11px] text-stone-400 hover:text-stone-600 ml-1"
                  >
                    取消
                  </button>
                </div>
              ) : (
                <span className={`text-[11px] px-1.5 py-0.5 rounded shrink-0 ${meta.color} ${meta.bg}`}>
                  {meta.label}
                </span>
              )}
            </div>

            {/* 关联角色 */}
            {item.attributes?.related_characters && (
              <p className="text-[11px] text-stone-400">关联：{item.attributes.related_characters}</p>
            )}

            {/* 转移历史（折叠） */}
            {item.transitions && item.transitions.length > 0 && (
              <div>
                <button
                  type="button"
                  onClick={() => toggleExpand(item.uuid)}
                  className="flex items-center gap-1 text-[11px] text-stone-400 hover:text-stone-600"
                >
                  {isExpanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                  状态转移记录 ({item.transitions.length})
                </button>
                {isExpanded && (
                  <div className="mt-1.5 space-y-1 max-h-32 overflow-y-auto">
                    {item.transitions.map(t => (
                      <div key={t.id} className="text-[11px] text-stone-500 flex items-start gap-1.5">
                        <span className={`shrink-0 ${STATUS_META[t.old_status]?.color || 'text-stone-400'}`}>
                          {STATUS_META[t.old_status]?.label || t.old_status}
                        </span>
                        <span className="text-stone-300">→</span>
                        <span className={`shrink-0 ${STATUS_META[t.new_status]?.color || 'text-stone-400'}`}>
                          {STATUS_META[t.new_status]?.label || t.new_status}
                        </span>
                        {t.chapter_number && (
                          <span className="text-stone-400 ml-1">第{t.chapter_number}章</span>
                        )}
                        <span className="text-stone-400 truncate ml-1">— {t.transition_reason}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* 手动改状态按钮 */}
            {!isEditing && (
              <button
                type="button"
                onClick={() => setEditingUuid(item.uuid)}
                className="text-[11px] text-stone-400 hover:text-emerald-600 flex items-center gap-0.5"
              >
                <Pencil size={10} />
                手动修改状态
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
