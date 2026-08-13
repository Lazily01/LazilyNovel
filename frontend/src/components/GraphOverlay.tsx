/**
 * 作品关系网络（G6 版）：默认给作者一张可阅读的人物关系图。
 *
 * - G6 力导向布局（替换手搓 SVG）
 * - 节点大小 = 关系数（度数中心性），核心角色一眼可见
 * - 支持：拖拽/缩放/点击聚焦/两人关系链查询（最短路径高亮）
 * - 右侧详情面板沿用原 GraphDetail（叙事连接/章节出处/删除错误关系）
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { motion } from 'motion/react';
import { toast } from 'sonner';
import {
  Focus,
  GitBranch,
  Maximize2,
  Move,
  Network,
  RefreshCw,
  Route,
  Trash2,
  UsersRound,
  X,
  ZoomIn,
} from 'lucide-react';
import {
  deleteGraphRelationship,
  getGraphInsight,
  getGraphPath,
  listGraphEntities,
  listGraphRelationships,
} from '../lib/api/stories';
import G6GraphCanvas, { translateRelation, type G6GraphEdge, type G6GraphNode } from './graph/G6GraphCanvas';

interface GraphNode extends G6GraphNode {
  labels: string[];
}

interface Props {
  storyId: number;
  open: boolean;
  onClose: () => void;
  initialFocus?: string | null;
}

const COLORS: Record<string, string> = {
  Character: '#0f766e',
  Location: '#15803d',
  Faction: '#b45309',
  Event: '#c2410c',
  Foreshadowing: '#2563eb',
  Item: '#be185d',
  Other: '#78716c',
};

const TYPE_LABELS: Record<string, string> = {
  Character: '角色',
  Person: '角色',
  Location: '地点',
  Faction: '势力',
  Event: '事件',
  Foreshadowing: '伏笔',
  Item: '物品',
  Other: '其他',
};

export default function GraphOverlay({ storyId, open, onClose, initialFocus }: Props) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<G6GraphEdge[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [viewMode, setViewMode] = useState<'focus' | 'all' | 'brain'>('focus');
  const [typeFilter, setTypeFilter] = useState<string>('all');
  const [pathMode, setPathMode] = useState(false);
  const [pathSource, setPathSource] = useState('');
  const [pathTarget, setPathTarget] = useState('');
  const [pathNodes, setPathNodes] = useState<Set<string> | null>(null);
  const [pathResult, setPathResult] = useState<{ path: string[]; edges: { type: string; fact: string }[] } | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [entities, relationshipResult, insight] = await Promise.all([
        listGraphEntities(storyId),
        listGraphRelationships(storyId),
        getGraphInsight(storyId),
      ]);
      const nextNodes: GraphNode[] = [];
      const nodeMap = new Set<string>();
      for (const [type, items] of Object.entries(entities)) {
        for (const item of items) {
          const name = item.name || '未命名';
          if (nodeMap.has(name)) continue;
          nodeMap.add(name);
          nextNodes.push({
            id: name,
            name,
            group: type,
            labels: [type],
            summary: item.summary || '',
            degree: insight.degrees[name] ?? 0,
          });
        }
      }
      setNodes(nextNodes);
      setEdges(
        relationshipResult.relationships
          .map((r): G6GraphEdge | null => {
            if (!r.source || !r.target) return null;
            return {
              source: r.source,
              target: r.target,
              fact: r.fact || r.description || '',
              relationType: r.relation_type || '关联',
              valid: r.is_valid !== false,
            };
          })
          .filter((e): e is G6GraphEdge => Boolean(e)),
      );
    } catch {
      setError('加载关系网络失败，请稍后重试。');
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    if (!open) return;
    // H12：重开时重置选中/视图/路径状态，避免上次残留的 selectedName 导致全部节点被 dimmed。
    // initialFocus effect 随后会按需再设选中（声明顺序在其后，会覆盖这里的 null）。
    setSelectedName(null);
    setViewMode('focus');
    setPathMode(false);
    setPathNodes(null);
    setPathResult(null);
    void loadData();
  }, [open, loadData]);

  // 初始聚焦
  useEffect(() => {
    if (open && initialFocus && nodes.some((n) => n.name === initialFocus)) {
      setSelectedName(initialFocus);
      setViewMode('focus');
    }
  }, [initialFocus, nodes, open]);

  const selected = nodes.find((n) => n.name === selectedName) ?? null;
  const selectedEdges = selected
    ? edges.filter((e) => e.source === selected.name || e.target === selected.name)
    : [];

  // 类型筛选：只看某类实体（角色/地点/事件…）之间的网络
  const typeCategories = useMemo(() => {
    const counts = new Map<string, number>();
    for (const n of nodes) {
      counts.set(n.group, (counts.get(n.group) ?? 0) + 1);
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([group, count]) => ({ group, count }));
  }, [nodes]);
  const typeFilteredNodes = useMemo(() => {
    if (typeFilter === 'all') return nodes;
    return nodes.filter((n) => n.group === typeFilter);
  }, [typeFilter, nodes]);
  const typeFilteredEdges = useMemo(() => {
    if (typeFilter === 'all') return edges;
    const names = new Set(typeFilteredNodes.map((n) => n.name));
    return edges.filter((e) => names.has(e.source) && names.has(e.target));
  }, [typeFilter, typeFilteredNodes, edges]);

  // 聚焦数据：选中节点时只显示它 + 直接相连的节点和线（其他线隐藏）
  const focusNodes = useMemo(() => {
    if (viewMode !== 'focus' || !selected) return typeFilteredNodes;
    const names = new Set<string>([selected.name]);
    for (const e of typeFilteredEdges) {
      if (e.source === selected.name) names.add(e.target);
      if (e.target === selected.name) names.add(e.source);
    }
    return typeFilteredNodes.filter((n) => names.has(n.name));
  }, [viewMode, selected, typeFilteredEdges, typeFilteredNodes]);
  const focusEdges = useMemo(() => {
    if (viewMode !== 'focus' || !selected) return typeFilteredEdges;
    return typeFilteredEdges.filter((e) => e.source === selected.name || e.target === selected.name);
  }, [viewMode, selected, typeFilteredEdges]);

  // 脑图数据：以选中节点为中心的一层关系（radial 放射布局）
  const brainNodes = useMemo(() => {
    if (viewMode !== 'brain' || !selected) return [];
    const names = new Set<string>([selected.name]);
    for (const e of typeFilteredEdges) {
      if (e.source === selected.name) names.add(e.target);
      if (e.target === selected.name) names.add(e.source);
    }
    return typeFilteredNodes.filter((n) => names.has(n.name));
  }, [viewMode, selected, typeFilteredEdges, typeFilteredNodes]);
  const brainEdges = useMemo(() => {
    if (viewMode !== 'brain' || !selected) return [];
    return typeFilteredEdges.filter((e) => e.source === selected.name || e.target === selected.name);
  }, [viewMode, selected, typeFilteredEdges]);

  // 路径查询：两人之间的最短关系链
  const queryPath = async () => {
    if (!pathSource || !pathTarget || pathSource === pathTarget) {
      toast.info('请选择两个不同的实体');
      return;
    }
    setPathMode(true);
    setPathNodes(null);
    setPathResult(null);
    try {
      const result = await getGraphPath(storyId, pathSource, pathTarget);
      if (result.found && result.path.length > 0) {
        setPathNodes(new Set(result.path));
        setPathResult({ path: result.path, edges: result.edges });
      } else {
        toast.info('这两个实体之间没有可展示的关系链（8 跳内）');
        setPathMode(false);
      }
    } catch {
      toast.error('关系链查询失败');
      setPathMode(false);
    }
  };

  const exitPathMode = () => {
    setPathMode(false);
    setPathNodes(null);
    setPathResult(null);
    setSelectedName(selectedName); // 触发状态刷新，取消路径高亮
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/65 p-2 backdrop-blur-sm sm:p-5">
      <motion.section
        initial={{ opacity: 0, scale: 0.98, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: 0.22, ease: 'easeOut' }}
        className="flex h-[min(900px,96vh)] w-[min(1440px,98vw)] flex-col overflow-hidden rounded-xl border border-stone-200 bg-[#fbfcfa] shadow-2xl"
        aria-label="作品关系网络"
      >
        <header className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-stone-200 bg-white px-4 py-3 sm:px-5">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700"><Network size={17} /></div>
          <div className="mr-auto min-w-0">
            <h2 className="text-base font-bold text-stone-900">人物关系网络</h2>
            <p className="mt-0.5 text-[11px] text-stone-400">
              {pathMode ? '正在查看两人关系链…' : '节点大小 = 关系数，一眼看出核心角色。'}
            </p>
          </div>
          <div className="hidden items-center gap-2 text-[10px] text-stone-500 md:flex">
            <span>{nodes.length} 个实体</span>
            <span className="h-3 w-px bg-stone-200" />
            <span>{edges.length} 条关联</span>
          </div>
          <button type="button" onClick={onClose} className="flex h-8 w-8 items-center justify-center rounded-lg text-stone-400 transition hover:bg-stone-100 hover:text-stone-700" title="关闭关系网络">
            <X size={17} />
          </button>
        </header>

        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-stone-200 bg-[#f7f8f5] px-4 py-2.5 sm:px-5">
          <div className="flex rounded-lg border border-stone-200 bg-white p-0.5" aria-label="网络视图">
            <ModeButton active={viewMode === 'focus' && !pathMode} onClick={() => { setViewMode('focus'); setPathMode(false); setPathNodes(null); }} icon={Focus}>人物脉络</ModeButton>
            <ModeButton active={viewMode === 'all' && !pathMode} onClick={() => { setViewMode('all'); setPathMode(false); setPathNodes(null); }} icon={Maximize2}>全部探索</ModeButton>
            <ModeButton active={viewMode === 'brain' && !pathMode} onClick={() => { if (!selectedName) toast.info('先点击一个角色，再看它的关系脑图'); else { setViewMode('brain'); setPathMode(false); setPathNodes(null); } }} icon={GitBranch}>脑图</ModeButton>
            <ModeButton active={pathMode} onClick={() => { setPathMode(true); setViewMode('all'); }} icon={Route}>关系链</ModeButton>
          </div>

          {pathMode && (
            <div className="flex items-center gap-1.5 rounded-lg border border-stone-200 bg-white px-2 py-1">
              <select
                value={pathSource}
                onChange={(e) => setPathSource(e.target.value)}
                className="h-7 max-w-[130px] rounded-md border border-stone-200 bg-white px-1.5 text-xs text-stone-700 outline-none"
                aria-label="起点实体"
              >
                <option value="">起点…</option>
                {nodes.map((n) => (
                  <option key={`s-${n.name}`} value={n.name}>{n.name}</option>
                ))}
              </select>
              <span className="text-stone-400">→</span>
              <select
                value={pathTarget}
                onChange={(e) => setPathTarget(e.target.value)}
                className="h-7 max-w-[130px] rounded-md border border-stone-200 bg-white px-1.5 text-xs text-stone-700 outline-none"
                aria-label="终点实体"
              >
                <option value="">终点…</option>
                {nodes.map((n) => (
                  <option key={`t-${n.name}`} value={n.name}>{n.name}</option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => void queryPath()}
                className="inline-flex h-7 items-center gap-1 rounded-md bg-emerald-700 px-2.5 text-xs font-semibold text-white transition hover:bg-emerald-800"
              >
                <Route size={11} /> 查询
              </button>
              {pathResult && (
                <button type="button" onClick={exitPathMode} className="text-[11px] text-stone-400 hover:text-stone-700">
                  退出高亮
                </button>
              )}
            </div>
          )}

          <button type="button" onClick={() => void loadData()} disabled={loading} className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-stone-500 transition hover:bg-white hover:text-stone-800 disabled:opacity-50" title="刷新关系网络">
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            <span className="hidden sm:inline">刷新</span>
          </button>
        </div>

        {(viewMode === 'focus' || viewMode === 'brain') && selectedName && (
          <div className="flex shrink-0 items-center gap-2 border-b border-emerald-100 bg-emerald-50/60 px-4 py-2 text-[11px] text-emerald-900">
            <Focus size={12} className="shrink-0 text-emerald-600" />
            <span className="min-w-0 truncate">
              {viewMode === 'brain' ? `脑图「${selectedName}」—— 一层关系放射展开` : `聚焦「${selectedName}」—— 只显示它的直接关系`}
            </span>
            <button
              type="button"
              onClick={() => setSelectedName(null)}
              className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-md bg-white px-2 py-1 text-[11px] font-semibold text-emerald-700 shadow-sm transition hover:bg-emerald-700 hover:text-white"
            >
              <X size={11} /> 退出
            </button>
          </div>
        )}

        {pathResult && (
          <div className="shrink-0 border-b border-amber-100 bg-amber-50/70 px-4 py-2 text-[11px] leading-5 text-amber-900">
            <span className="font-semibold">关系链：</span>
            {pathResult.path.map((name, i) => (
              <span key={name}>
                <button
                  type="button"
                  onClick={() => setSelectedName(name)}
                  className="font-semibold text-amber-800 underline-offset-2 hover:underline"
                >
                  {name}
                </button>
                {i < pathResult.path.length - 1 && <span className="mx-1 text-amber-600">→</span>}
              </span>
            ))}
            {pathResult.edges.length > 0 && (
              <span className="ml-2 text-amber-700/80">
                · {pathResult.edges[0].fact ? pathResult.edges[0].fact.slice(0, 60) : pathResult.edges[0].type}
              </span>
            )}
          </div>
        )}

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <div className="relative min-h-[390px] flex-1 overflow-hidden bg-[#f1f4ee]">
            {loading && <div className="absolute inset-0 z-20 flex items-center justify-center bg-[#f1f4ee]/85 text-xs text-stone-500">正在读取人物关系…</div>}
            {error && <div className="absolute inset-0 z-20 flex items-center justify-center px-6 text-center text-xs text-rose-600">{error}</div>}
            {!loading && (viewMode === 'brain' ? brainNodes.length > 0 : viewMode === 'focus' ? (focusNodes.length > 0) : typeFilteredNodes.length > 0) && (
              <G6GraphCanvas
                nodes={viewMode === 'brain' ? brainNodes : viewMode === 'focus' ? focusNodes : typeFilteredNodes}
                edges={viewMode === 'brain' ? brainEdges : viewMode === 'focus' ? focusEdges : typeFilteredEdges}
                selectedName={viewMode === 'focus' ? selectedName : null}
                pathNodes={pathMode ? pathNodes : null}
                layoutType={viewMode === 'brain' ? 'radial' : 'force'}
                onSelect={(name) => setSelectedName(name || null)}
              />
            )}
            {!loading && typeCategories.length > 1 && viewMode !== 'brain' && (
              <div className="absolute left-3 top-3 z-10 flex max-w-[calc(100%-24px)] flex-wrap items-center gap-1 rounded-xl border border-stone-200 bg-white/90 p-1 shadow-sm backdrop-blur-sm">
                <TypeChip
                  label="全部"
                  count={nodes.length}
                  active={typeFilter === 'all'}
                  onClick={() => setTypeFilter('all')}
                />
                {typeCategories.map(({ group, count }) => (
                  <TypeChip
                    key={group}
                    label={TYPE_LABELS[group] || group}
                    count={count}
                    active={typeFilter === group}
                    onClick={() => setTypeFilter(group)}
                  />
                ))}
              </div>
            )}
            {!loading && viewMode === 'brain' && brainNodes.length === 0 && !error && (
              <div className="absolute inset-0 z-20 flex flex-col items-center justify-center px-6 text-center text-stone-400">
                <GitBranch size={24} className="text-stone-300" />
                <p className="mt-3 text-sm font-semibold text-stone-700">先选择一个角色</p>
                <p className="mt-1 text-xs leading-5">点击图上的角色，查看它的关系脑图。</p>
              </div>
            )}
            {!loading && nodes.length === 0 && !error && (
              <div className="absolute inset-0 flex flex-col items-center justify-center px-6 text-center text-stone-400">
                <Network size={24} className="text-stone-300" />
                <p className="mt-3 text-sm font-semibold text-stone-700">没有可展示的关系</p>
                <p className="mt-1 text-xs leading-5">先去「设定」页同步作品记忆，再回来看关系网络。</p>
              </div>
            )}
            <div className="pointer-events-none absolute bottom-3 left-3 z-10 flex items-center gap-2 rounded-lg border border-stone-200 bg-white/90 px-2.5 py-1.5 text-[10px] text-stone-500 shadow-sm">
              <span className="inline-flex items-center gap-1"><Move size={11} /> 拖拽</span>
              <span className="inline-flex items-center gap-1"><ZoomIn size={11} /> 滚轮缩放</span>
              <span className="hidden items-center gap-1 sm:inline-flex">节点越大 = 关系越多</span>
            </div>
          </div>

          <aside className="max-h-[43%] shrink-0 overflow-y-auto border-t border-stone-200 bg-white lg:max-h-none lg:w-[340px] lg:border-l lg:border-t-0">
            <GraphDetail
              storyId={storyId}
              selected={selected}
              edges={selectedEdges}
              onFocus={() => setViewMode('focus')}
              onSelect={setSelectedName}
              onDeleted={() => void loadData()}
            />
          </aside>
        </div>
      </motion.section>
    </div>
  );
}

function GraphDetail({
  storyId,
  selected,
  edges,
  onFocus,
  onSelect,
  onDeleted,
}: {
  storyId: number;
  selected: GraphNode | null;
  edges: G6GraphEdge[];
  onFocus: () => void;
  onSelect: (name: string) => void;
  onDeleted: () => void;
}) {
  if (!selected) {
    return (
      <div className="flex h-full min-h-[150px] flex-col justify-center px-5 text-stone-400">
        <Network size={23} className="text-emerald-500" />
        <p className="mt-3 text-sm font-semibold text-stone-700">选择一个人物或实体</p>
        <p className="mt-1 text-xs leading-5">这里会显示它在故事中的关系证据和叙事连接。</p>
      </div>
    );
  }

  const color = COLORS[selected.group] || COLORS.Other;
  return (
    <div className="px-5 py-5">
      <div className="flex items-start gap-3">
        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-base font-bold text-white" style={{ background: `linear-gradient(135deg, ${color}, ${color}cc)` }}>
          {selected.name.slice(0, 1)}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-base font-bold text-stone-900">{selected.name}</h3>
            <span className="rounded-md px-1.5 py-0.5 text-[10px] font-medium" style={{ color, background: `${color}14` }}>{TYPE_LABELS[selected.group] || selected.group}</span>
          </div>
          <p className="mt-1 text-[11px] text-stone-400">
            {selected.degree} 条关联 · 点击图上的节点可切换
          </p>
        </div>
      </div>
      {selected.summary && <p className="mt-4 text-xs leading-6 text-stone-600">{selected.summary}</p>}
      <button type="button" onClick={onFocus} className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-lg bg-emerald-700 px-2.5 text-[11px] font-semibold text-white transition hover:bg-emerald-800">
        <Focus size={13} /> 聚焦此人物
      </button>

      <section className="mt-6 border-t border-stone-200 pt-4">
        <div className="flex items-center gap-2 text-xs font-semibold text-stone-800"><UsersRound size={14} className="text-emerald-600" /> 叙事连接</div>
        <div className="mt-3 space-y-3">
          {edges.length === 0 ? (
            <p className="text-xs leading-5 text-stone-400">当前筛选下没有关联证据。</p>
          ) : (
            edges.slice(0, 12).map((edge, index) => {
              const otherName = edge.source === selected.name ? edge.target : edge.source;
              return (
                <div key={`${edge.source}-${edge.target}-${index}`} className="group block w-full border-l-2 border-stone-200 pl-3 transition hover:border-emerald-500">
                  <button type="button" onClick={() => onSelect(otherName)} className="w-full text-left">
                    <div className="flex items-center gap-1.5 text-xs">
                      <span className="font-semibold text-stone-800">{otherName}</span>
                      <EvidenceBadge valid={edge.valid} />
                    </div>
                    <p className="mt-1 text-[11px] leading-5 text-stone-500">{translateRelation(edge.relationType)}{edge.fact ? ` · ${truncate(edge.fact, 72)}` : ''}</p>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (!window.confirm(`删除「${edge.source} → ${edge.target}」这条关系？\n\n${edge.fact || edge.relationType}`)) return;
                      void deleteGraphRelationship(storyId, {
                        source: edge.source,
                        target: edge.target,
                        relation_type: edge.relationType,
                        fact: edge.fact,  // M19：不传 fact 会误删同 source+target+relation_type 的所有边
                      })
                        .then((res) => {
                          if (res.ok) {
                            toast.success('已删除该关系');
                            onDeleted();
                          } else {
                            toast.error('未找到该关系');
                          }
                        })
                        .catch((err: unknown) => {
                          toast.error(err instanceof Error ? err.message : '删除失败');
                        });
                    }}
                    className="mt-1 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-stone-300 transition hover:bg-rose-50 hover:text-rose-600"
                  >
                    <Trash2 size={10} /> 删除（AI 判断有误时修正）
                  </button>
                </div>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}

function ModeButton({ active, onClick, icon: Icon, children }: { active: boolean; onClick: () => void; icon: typeof Focus; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} className={`inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[11px] font-semibold transition ${active ? 'bg-emerald-700 text-white shadow-sm' : 'text-stone-500 hover:bg-stone-100 hover:text-stone-800'}`}>
      <Icon size={12} /> {children}
    </button>
  );
}

function TypeChip({ label, count, active, onClick }: { label: string; count: number; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex h-6 items-center gap-1 rounded-lg px-2 text-[11px] font-medium transition ${
        active ? 'bg-emerald-700 text-white shadow-sm' : 'text-stone-500 hover:bg-stone-100 hover:text-stone-800'
      }`}
    >
      {label}
      <span className={`text-[10px] tabular-nums ${active ? 'text-emerald-100' : 'text-stone-400'}`}>{count}</span>
    </button>
  );
}

function EvidenceBadge({ valid }: { valid: boolean }) {
  return valid
    ? <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[9px] font-medium text-emerald-700">明确</span>
    : <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[9px] font-medium text-stone-500">已失效</span>;
}

function truncate(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length)}…` : value;
}
