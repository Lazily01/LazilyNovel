/**
 * 作品关系网络：默认给作者一张可阅读的人物关系图，而不是一整屏无法辨识的节点。
 * 保留 SVG 的可访问性，并提供缩放、拖拽、聚焦和全局探索。
 */
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent, type WheelEvent } from 'react';
import { motion } from 'motion/react';
import { toast } from 'sonner';
import {
  Focus,
  Maximize2,
  Move,
  Network,
  RefreshCw,
  RotateCcw,
  Trash2,
  UsersRound,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  deleteGraphRelationship,
  listGraphEntities,
  listGraphRelationships,
  type GraphRelationship,
} from '../lib/api/stories';

interface GraphNode {
  id: string;
  name: string;
  group: string;
  summary: string;
}

interface GraphEdge {
  source: string;
  target: string;
  fact: string;
  relationType: string;
  mode: 'direct' | 'cooccurrence';
  chapterCount?: number;
  /** 关系出处章节号 */
  chapters?: number[];
  /** 是否仍有效（false=已被更新信息矛盾的旧关系） */
  isValid?: boolean;
}

interface Props {
  storyId: number;
  open: boolean;
  onClose: () => void;
  initialFocus?: string | null;
}

interface Point {
  x: number;
  y: number;
}

interface ViewTransform {
  x: number;
  y: number;
  scale: number;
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
  Location: '地点',
  Faction: '势力',
  Event: '事件',
  Foreshadowing: '伏笔',
  Item: '物品',
  Other: '其他',
};

const DEFAULT_COLOR = '#78716c';
const VIEWBOX_WIDTH = 1120;
const VIEWBOX_HEIGHT = 720;
const INITIAL_TRANSFORM: ViewTransform = { x: 0, y: 0, scale: 1 };

export default function GraphOverlay({ storyId, open, onClose, initialFocus }: Props) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [viewMode, setViewMode] = useState<'focus' | 'all'>('focus');
  const [entityScope, setEntityScope] = useState<'all' | 'characters'>('all');
  const [relationFilter, setRelationFilter] = useState<'all' | 'direct' | 'cooccurrence'>('all');
  const [relationshipSource, setRelationshipSource] = useState<'direct' | 'cooccurrence' | 'unavailable' | undefined>();

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [entities, relationshipResult] = await Promise.all([
        listGraphEntities(storyId),
        listGraphRelationships(storyId),
      ]);
      const nextNodes: GraphNode[] = [];
      const nodeMap = new Set<string>();
      for (const [type, items] of Object.entries(entities)) {
        for (const item of items) {
          const name = item.name || '未命名';
          const id = `${type}:${name}`;
          if (nodeMap.has(id)) continue;
          nodeMap.add(id);
          nextNodes.push({ id, name, group: type, summary: item.summary || '' });
        }
      }
      setNodes(nextNodes);
      setEdges(
        relationshipResult.relationships
          .map(normalizeEdge)
          .filter((edge): edge is GraphEdge => Boolean(edge))
          // 时间衰减：失效边（被更新信息矛盾的旧关系）默认不展示
          .filter((edge) => edge.isValid !== false),
      );
      setRelationshipSource(relationshipResult.source);
    } catch {
      setError('加载关系网络失败，请稍后重试。');
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    if (open) void loadData();
  }, [open, loadData]);

  const filteredEdges = useMemo(
    () => edges.filter((edge) => relationFilter === 'all' || edge.mode === relationFilter),
    [edges, relationFilter],
  );

  const preferredFocus = useMemo(() => findPreferredFocus(nodes, filteredEdges, initialFocus), [nodes, filteredEdges, initialFocus]);

  useEffect(() => {
    if (!open || !preferredFocus) return;
    setSelectedName((current) => (current && nodes.some((node) => node.name === current) ? current : preferredFocus));
  }, [nodes, open, preferredFocus]);

  useEffect(() => {
    if (open && initialFocus && nodes.some((node) => node.name === initialFocus)) {
      setSelectedName(initialFocus);
      setViewMode('focus');
    }
  }, [initialFocus, nodes, open]);

  const selected = nodes.find((node) => node.name === selectedName) ?? null;
  const graphNodes = useMemo(() => {
    if (viewMode === 'all') {
      return entityScope === 'characters' ? nodes.filter((node) => node.group === 'Character') : nodes;
    }
    if (!selected) return [];
    const connectedNames = new Set<string>([selected.name]);
    for (const edge of filteredEdges) {
      if (edge.source === selected.name) connectedNames.add(edge.target);
      if (edge.target === selected.name) connectedNames.add(edge.source);
    }
    return nodes.filter((node) => connectedNames.has(node.name));
  }, [entityScope, filteredEdges, nodes, selected, viewMode]);

  const graphNodeNames = useMemo(() => new Set(graphNodes.map((node) => node.name)), [graphNodes]);
  const graphEdges = useMemo(
    () => filteredEdges.filter((edge) => {
      if (!graphNodeNames.has(edge.source) || !graphNodeNames.has(edge.target)) return false;
      // 人物脉络只保留中心人物的一层连接，避免关联对象之间的旁支淹没主线。
      return viewMode !== 'focus' || !selected || edge.source === selected.name || edge.target === selected.name;
    }),
    [filteredEdges, graphNodeNames, selected, viewMode],
  );
  const selectedEdges = selected
    ? filteredEdges.filter((edge) => edge.source === selected.name || edge.target === selected.name)
    : [];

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
              {viewMode === 'focus' ? '从一个人物出发，阅读他和剧情的连接。' : '全局探索模式，缩放后查看每个实体。'}
            </p>
          </div>
          <div className="hidden items-center gap-2 text-[10px] text-stone-500 md:flex">
            <span>{nodes.length} 个实体</span>
            <span className="h-3 w-px bg-stone-200" />
            <span>{filteredEdges.length} 条关联</span>
          </div>
          <button type="button" onClick={onClose} className="flex h-8 w-8 items-center justify-center rounded-lg text-stone-400 transition hover:bg-stone-100 hover:text-stone-700" title="关闭关系网络">
            <X size={17} />
          </button>
        </header>

        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-stone-200 bg-[#f7f8f5] px-4 py-2.5 sm:px-5">
          <div className="flex rounded-lg border border-stone-200 bg-white p-0.5" aria-label="网络视图">
            <ModeButton active={viewMode === 'focus'} onClick={() => setViewMode('focus')} icon={Focus}>人物脉络</ModeButton>
            <ModeButton active={viewMode === 'all'} onClick={() => setViewMode('all')} icon={Maximize2}>全部探索</ModeButton>
          </div>
          {viewMode === 'all' && (
            <div className="flex rounded-lg bg-stone-200/70 p-0.5" aria-label="实体范围">
              <FilterButton active={entityScope === 'all'} onClick={() => setEntityScope('all')}>全部实体</FilterButton>
              <FilterButton active={entityScope === 'characters'} onClick={() => setEntityScope('characters')}>仅角色</FilterButton>
            </div>
          )}
          <select
            value={relationFilter}
            onChange={(event) => setRelationFilter(event.target.value as typeof relationFilter)}
            className="h-8 rounded-lg border border-stone-200 bg-white px-2 text-xs text-stone-600 outline-none transition focus:border-emerald-500"
            aria-label="关系证据筛选"
          >
            <option value="all">全部证据</option>
            <option value="direct">明确关系</option>
            <option value="cooccurrence">同章共现</option>
          </select>
          <EvidenceLegend source={relationshipSource} />
          <button type="button" onClick={() => void loadData()} disabled={loading} className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-stone-500 transition hover:bg-white hover:text-stone-800 disabled:opacity-50" title="刷新关系网络">
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            <span className="hidden sm:inline">刷新</span>
          </button>
        </div>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <div className="relative min-h-[390px] flex-1 overflow-hidden bg-[#f1f4ee]">
            {loading && <div className="absolute inset-0 z-20 flex items-center justify-center bg-[#f1f4ee]/85 text-xs text-stone-500">正在读取人物关系…</div>}
            {error && <div className="absolute inset-0 z-20 flex items-center justify-center px-6 text-center text-xs text-rose-600">{error}</div>}
            {!loading && graphNodes.length > 0 && (
              <StoryNetworkSvg
                nodes={graphNodes}
                edges={graphEdges}
                selected={selected}
                focusName={viewMode === 'focus' ? selected?.name ?? null : null}
                viewMode={viewMode}
                onSelect={setSelectedName}
              />
            )}
            {!loading && graphNodes.length === 0 && !error && (
              <div className="absolute inset-0 flex flex-col items-center justify-center px-6 text-center text-stone-400">
                <Network size={24} className="text-stone-300" />
                <p className="mt-3 text-sm font-semibold text-stone-700">没有可展示的关系</p>
                <p className="mt-1 text-xs leading-5">切换证据筛选，或同步更多章节后再查看。</p>
              </div>
            )}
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

function StoryNetworkSvg({
  nodes,
  edges,
  selected,
  focusName,
  viewMode,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selected: GraphNode | null;
  focusName: string | null;
  viewMode: 'focus' | 'all';
  onSelect: (name: string) => void;
}) {
  const [transform, setTransform] = useState<ViewTransform>(INITIAL_TRANSFORM);
  const panRef = useRef<{ pointerId: number; x: number; y: number; originX: number; originY: number } | null>(null);
  const positions = useMemo(() => layoutStoryNodes(nodes, edges, focusName), [edges, focusName, nodes]);
  const selectedNames = useMemo(() => {
    const result = new Set<string>();
    if (!selected) return result;
    result.add(selected.name);
    for (const edge of edges) {
      if (edge.source === selected.name) result.add(edge.target);
      if (edge.target === selected.name) result.add(edge.source);
    }
    return result;
  }, [edges, selected]);

  useEffect(() => setTransform(INITIAL_TRANSFORM), [focusName, viewMode]);

  const updateZoom = (delta: number) => {
    setTransform((current) => ({ ...current, scale: clamp(current.scale + delta, 0.55, 2.8) }));
  };

  const onWheel = (event: WheelEvent<SVGSVGElement>) => {
    updateZoom(event.deltaY > 0 ? -0.12 : 0.12);
  };

  const onPointerDown = (event: PointerEvent<SVGSVGElement>) => {
    const target = event.target as Element;
    if (target.closest('[data-graph-node]')) return;
    panRef.current = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      originX: transform.x,
      originY: transform.y,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const onPointerMove = (event: PointerEvent<SVGSVGElement>) => {
    const pan = panRef.current;
    if (!pan || pan.pointerId !== event.pointerId) return;
    setTransform((current) => ({
      ...current,
      x: pan.originX + (event.clientX - pan.x),
      y: pan.originY + (event.clientY - pan.y),
    }));
  };

  const endPan = (event: PointerEvent<SVGSVGElement>) => {
    if (panRef.current?.pointerId === event.pointerId) {
      panRef.current = null;
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  return (
    <div className="relative h-full min-h-[390px]">
      <svg
        viewBox={`0 0 ${VIEWBOX_WIDTH} ${VIEWBOX_HEIGHT}`}
        className="h-full w-full touch-none"
        role="img"
        aria-label="作品人物关系网络，可拖拽和缩放"
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPan}
        onPointerCancel={endPan}
      >
        <defs>
          <pattern id="story-network-grid" width="30" height="30" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r="1" fill="#cbd5c9" opacity="0.7" />
          </pattern>
        </defs>
        <rect width={VIEWBOX_WIDTH} height={VIEWBOX_HEIGHT} fill="url(#story-network-grid)" />
        <g transform={`translate(${transform.x} ${transform.y}) scale(${transform.scale})`}>
          {edges.map((edge, index) => {
            const from = positions.get(edge.source);
            const to = positions.get(edge.target);
            if (!from || !to) return null;
            const active = Boolean(selected && (edge.source === selected.name || edge.target === selected.name));
            const isFocusLink = focusName && (edge.source === focusName || edge.target === focusName);
            const midpoint = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 };
            return (
              <g key={`${edge.source}-${edge.target}-${index}`} opacity={selected && !active ? 0.16 : 1}>
                <line
                  x1={from.x}
                  y1={from.y}
                  x2={to.x}
                  y2={to.y}
                  stroke={edge.mode === 'direct' ? '#52716c' : '#b6c0b6'}
                  strokeWidth={active || isFocusLink ? (edge.mode === 'direct' ? 2.4 : 1.7) : edge.mode === 'direct' ? 1.5 : 1.1}
                  strokeDasharray={edge.mode === 'cooccurrence' ? '6 7' : undefined}
                  strokeLinecap="round"
                />
                {viewMode === 'focus' && isFocusLink && edge.mode === 'direct' && edge.relationType && (
                  <text x={midpoint.x} y={midpoint.y - 7} textAnchor="middle" fontSize="11" fontWeight="600" fill={edge.mode === 'direct' ? '#35605a' : '#718174'}>
                    {truncate(edge.relationType, 11)}
                  </text>
                )}
              </g>
            );
          })}
          {nodes.map((node) => {
            const point = positions.get(node.name);
            if (!point) return null;
            const color = COLORS[node.group] || DEFAULT_COLOR;
            const isFocus = focusName === node.name;
            const isSelected = selected?.name === node.name;
            const emphasized = !selected || selectedNames.has(node.name);
            const nodeRadius = isFocus ? 28 : isSelected ? 22 : viewMode === 'focus' ? 17 : 12;
            const showLabel = viewMode === 'focus' || isSelected || transform.scale > 1.05;
            return (
              <g
                key={node.id}
                data-graph-node="true"
                role="button"
                tabIndex={0}
                aria-label={`聚焦${node.name}`}
                onClick={() => onSelect(node.name)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') onSelect(node.name);
                }}
                className="cursor-pointer outline-none"
                opacity={emphasized ? 1 : 0.23}
              >
                <circle cx={point.x} cy={point.y} r={nodeRadius + 10} fill="transparent" />
                {isFocus && <circle cx={point.x} cy={point.y} r={nodeRadius + 8} fill={`${color}18`} stroke={`${color}55`} strokeWidth="1" />}
                <circle cx={point.x} cy={point.y} r={nodeRadius} fill="#fff" stroke={color} strokeWidth={isSelected || isFocus ? 2.8 : 1.7} />
                <circle cx={point.x} cy={point.y} r={Math.max(7, nodeRadius - 8)} fill={color} />
                <text x={point.x} y={point.y + 4} textAnchor="middle" fontSize={isFocus ? '12' : '9'} fontWeight="700" fill="#fff" pointerEvents="none">
                  {node.name.slice(0, 2)}
                </text>
                {showLabel && (
                  <text x={point.x} y={point.y + nodeRadius + 18} textAnchor="middle" fontSize={isFocus ? '14' : '11.5'} fontWeight={isFocus || isSelected ? '700' : '500'} fill={isFocus ? '#115e59' : '#334155'} pointerEvents="none">
                    {truncate(node.name, isFocus ? 16 : 11)}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
      <div className="absolute bottom-3 left-3 flex items-center gap-2 rounded-lg border border-stone-200 bg-white/90 px-2 py-1.5 shadow-sm">
        <span className="hidden items-center gap-1 text-[10px] text-stone-500 sm:inline-flex"><Move size={11} /> 拖拽画布</span>
        <div className="flex items-center gap-0.5 border-l border-stone-200 pl-1.5">
          <IconButton label="缩小" onClick={() => updateZoom(-0.15)}><ZoomOut size={13} /></IconButton>
          <span className="w-9 text-center text-[10px] tabular-nums text-stone-500">{Math.round(transform.scale * 100)}%</span>
          <IconButton label="放大" onClick={() => updateZoom(0.15)}><ZoomIn size={13} /></IconButton>
          <IconButton label="重置视图" onClick={() => setTransform(INITIAL_TRANSFORM)}><RotateCcw size={13} /></IconButton>
        </div>
      </div>
      <div className="pointer-events-none absolute left-3 top-3 max-w-[230px] rounded-lg bg-white/85 px-2.5 py-1.5 text-[10px] leading-4 text-stone-500 shadow-sm">
        实线为明确关系，虚线为同章共现证据。
      </div>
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
  edges: GraphEdge[];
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

  const color = COLORS[selected.group] || DEFAULT_COLOR;
  return (
    <div className="px-5 py-5">
      <div className="flex items-start gap-3">
        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-base font-bold text-white" style={{ background: color }}>
          {selected.name.slice(0, 1)}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-base font-bold text-stone-900">{selected.name}</h3>
            <span className="rounded-md px-1.5 py-0.5 text-[10px] font-medium" style={{ color, background: `${color}14` }}>{TYPE_LABELS[selected.group] || selected.group}</span>
          </div>
          <p className="mt-1 text-[11px] text-stone-400">{edges.length} 条关联证据</p>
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
                      <EvidenceBadge mode={edge.mode} />
                      {edge.chapters && edge.chapters.length > 0 && (
                        <span className="shrink-0 rounded bg-emerald-50 px-1 py-px text-[9px] font-medium text-emerald-700">
                          第{edge.chapters.slice(0, 3).join('/')}章{edge.chapters.length > 3 ? '…' : ''}
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-[11px] leading-5 text-stone-500">{edge.relationType}{edge.fact ? ` · ${truncate(edge.fact, 72)}` : ''}</p>
                  </button>
                  {edge.mode === 'direct' && (
                    <button
                      type="button"
                      onClick={() => {
                        if (!window.confirm(`删除「${edge.source} → ${edge.target}」这条关系？\n\n${edge.fact || edge.relationType}`)) return;
                        void deleteGraphRelationship(storyId, {
                          source: edge.source,
                          target: edge.target,
                          relation_type: edge.relationType,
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
                  )}
                </div>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}

function EvidenceLegend({ source }: { source?: 'direct' | 'cooccurrence' | 'unavailable' }) {
  if (source === 'unavailable') return <span className="text-[10px] text-stone-400">暂无关系证据</span>;
  return (
    <div className="hidden items-center gap-2 text-[10px] text-stone-500 xl:flex">
      <span className="inline-flex items-center gap-1"><span className="h-px w-3 bg-[#52716c]" /> 明确关系</span>
      <span className="inline-flex items-center gap-1"><span className="h-px w-3 border-t border-dashed border-[#8ea08e]" /> 同章共现</span>
      {source === 'cooccurrence' && <span className="text-amber-700">当前以共现证据为主</span>}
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

function FilterButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} className={`h-7 rounded-md px-2.5 text-[11px] font-medium transition ${active ? 'bg-white text-emerald-700 shadow-sm' : 'text-stone-500 hover:text-stone-800'}`}>
      {children}
    </button>
  );
}

function IconButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return <button type="button" onClick={onClick} className="flex h-6 w-6 items-center justify-center rounded text-stone-500 transition hover:bg-stone-100 hover:text-stone-800" title={label} aria-label={label}>{children}</button>;
}

function EvidenceBadge({ mode }: { mode: GraphEdge['mode'] }) {
  return mode === 'direct'
    ? <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[9px] font-medium text-emerald-700">明确</span>
    : <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[9px] font-medium text-stone-500">共现</span>;
}

function layoutStoryNodes(nodes: GraphNode[], edges: GraphEdge[], focusName: string | null) {
  if (focusName) return layoutFocusedNodes(nodes, edges, focusName);
  const positions = new Map<string, Point>();
  const groups = new Map<string, GraphNode[]>();
  for (const node of nodes) groups.set(node.group, [...(groups.get(node.group) ?? []), node]);
  const groupList = Array.from(groups.values());
  const center = { x: VIEWBOX_WIDTH / 2, y: VIEWBOX_HEIGHT / 2 };
  const groupRadius = groupList.length <= 1 ? 0 : 260;
  groupList.forEach((group, groupIndex) => {
    const groupAngle = (Math.PI * 2 * groupIndex) / groupList.length - Math.PI / 2;
    const groupCenter = {
      x: center.x + groupRadius * Math.cos(groupAngle),
      y: center.y + groupRadius * Math.sin(groupAngle),
    };
    const nodeRadius = group.length <= 1 ? 0 : Math.min(130, 42 + group.length * 8);
    group.forEach((node, nodeIndex) => {
      const angle = (Math.PI * 2 * nodeIndex) / Math.max(group.length, 1) + groupIndex * 0.37;
      positions.set(node.name, {
        x: groupCenter.x + nodeRadius * Math.cos(angle),
        y: groupCenter.y + nodeRadius * Math.sin(angle),
      });
    });
  });
  return positions;
}

function layoutFocusedNodes(nodes: GraphNode[], edges: GraphEdge[], focusName: string) {
  const positions = new Map<string, Point>();
  const center = { x: VIEWBOX_WIDTH / 2, y: VIEWBOX_HEIGHT / 2 };
  positions.set(focusName, center);
  const related = nodes.filter((node) => node.name !== focusName).sort((left, right) => relationDegree(right.name, edges) - relationDegree(left.name, edges));
  const radius = related.length <= 4 ? 245 : related.length <= 8 ? 270 : 310;
  related.forEach((node, index) => {
    const angle = (Math.PI * 2 * index) / related.length - Math.PI / 2;
    positions.set(node.name, {
      x: center.x + radius * Math.cos(angle),
      y: center.y + radius * Math.sin(angle),
    });
  });
  return positions;
}

function findPreferredFocus(nodes: GraphNode[], edges: GraphEdge[], initialFocus?: string | null) {
  if (initialFocus && nodes.some((node) => node.name === initialFocus)) return initialFocus;
  const candidates = nodes.filter((node) => node.group === 'Character');
  const pool = candidates.length > 0 ? candidates : nodes;
  return [...pool].sort((left, right) => relationDegree(right.name, edges) - relationDegree(left.name, edges))[0]?.name ?? null;
}

function relationDegree(name: string, edges: GraphEdge[]) {
  return edges.reduce((total, edge) => total + Number(edge.source === name || edge.target === name), 0);
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function truncate(value: string, length: number) {
  return value.length > length ? `${value.slice(0, length)}…` : value;
}

function normalizeEdge(relationship: GraphRelationship): GraphEdge | null {
  if (!relationship.source || !relationship.target) return null;
  return {
    source: relationship.source,
    target: relationship.target,
    fact: relationship.fact || relationship.description || '',
    relationType: relationship.relation_type || '关联',
    mode: relationship.mode || (relationship.relation_type === '同章共现' ? 'cooccurrence' : 'direct'),
    chapterCount: relationship.chapter_count,
    chapters: relationship.chapters,
    isValid: relationship.is_valid,
  };
}
