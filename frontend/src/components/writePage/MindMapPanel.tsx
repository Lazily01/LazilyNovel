/**
 * 情节脑图 + 知识图谱面板。
 * 两个 tab：
 * - 情节脑图：从章节内容提取伏笔/冲突/转折/动机（原有功能）
 * - 知识图谱：从 Graphiti 拉取实体和关系，力导向图可视化
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowRight,
  GitBranch,
  Loader2,
  Network,
  RefreshCw,
  Users,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  analyzeMindmap,
  type MindmapNode,
  type MindmapResponse,
} from '../../api';
import { listGraphCharacters, type GraphCharacter } from '../../lib/api/stories';

interface Props {
  storyId: number;
}

type TabKey = 'mindmap' | 'graph';

// ─── 情节脑图常量 ────────────────────────────────────

const TYPE_LABELS: Record<string, string> = {
  foreshadow: '伏笔',
  conflict: '冲突',
  turning_point: '转折',
  motivation: '动机',
};

const TYPE_COLORS: Record<string, { bg: string; text: string; border: string; dot: string }> = {
  foreshadow: { bg: 'bg-purple-50', text: 'text-purple-700', border: 'border-purple-200', dot: 'bg-purple-500' },
  conflict: { bg: 'bg-red-50', text: 'text-red-700', border: 'border-red-200', dot: 'bg-red-500' },
  turning_point: { bg: 'bg-amber-50', text: 'text-amber-700', border: 'border-amber-200', dot: 'bg-amber-500' },
  motivation: { bg: 'bg-blue-50', text: 'text-blue-700', border: 'border-blue-200', dot: 'bg-blue-500' },
};

// ─── 知识图谱节点颜色 ────────────────────────────────

const GRAPH_NODE_COLORS: Record<string, string> = {
  Character: '#10b981',
  Faction: '#8b5cf6',
  Location: '#f59e0b',
  Foreshadowing: '#ec4899',
  Item: '#6366f1',
  Event: '#ef4444',
  Entity: '#6b7280',
};

// ─── 主组件 ────────────────────────────────────────────

export default function MindMapPanel({ storyId }: Props) {
  const [tab, setTab] = useState<TabKey>('mindmap');

  return (
    <div className="flex flex-col h-full">
      {/* Tab 切换 */}
      <div className="px-4 pt-1 pb-0 border-b border-stone-100 shrink-0">
        <div className="flex items-center gap-1 bg-stone-100 rounded-lg p-0.5 mb-2">
          <TabBtn active={tab === 'mindmap'} onClick={() => setTab('mindmap')}>
            <GitBranch size={11} /> 情节脑图
          </TabBtn>
          <TabBtn active={tab === 'graph'} onClick={() => setTab('graph')}>
            <Network size={11} /> 知识图谱
          </TabBtn>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {tab === 'mindmap' ? <MindmapTab storyId={storyId} /> : <GraphTab storyId={storyId} />}
      </div>
    </div>
  );
}

function TabBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={`flex-1 flex items-center justify-center gap-1 px-2 py-1.5 text-[10px] font-medium rounded-md transition ${
        active ? 'bg-white text-stone-800 shadow-sm' : 'text-stone-500 hover:text-stone-700'
      }`}
    >
      {children}
    </button>
  );
}

// ═══════════════════════════════════════════════════════
// Tab 1: 情节脑图（原有功能）
// ═══════════════════════════════════════════════════════

function MindmapTab({ storyId }: { storyId: number }) {
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<MindmapResponse | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);

  const handleAnalyze = useCallback(async () => {
    setLoading(true);
    setSelectedNodeId(null);
    try {
      const result = await analyzeMindmap(storyId);
      setData(result);
      if (result.nodes.length === 0) {
        toast.info('未识别到情节结构节点，可能章节内容较少');
      } else {
        toast.success(`已提取 ${result.nodes.length} 个情节节点`);
      }
    } catch (err: unknown) {
      toast.error('情节脑图分析失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  const selectedNode = data?.nodes.find((n) => n.id === selectedNodeId) ?? null;

  if (!data && !loading) {
    return (
      <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
        <GitBranch size={32} className="text-fuchsia-300 mb-4" />
        <p className="text-xs text-stone-500 leading-relaxed mb-4">
          自动识别伏笔、冲突、转折与角色动机<br />
          构建情节结构关系图
        </p>
        <button
          onClick={handleAnalyze}
          className="h-9 px-5 rounded-lg bg-fuchsia-600 text-white text-xs font-medium hover:bg-fuchsia-700 transition flex items-center gap-1.5"
        >
          <RefreshCw size={12} />
          开始分析
        </button>
      </div>
    );
  }

  return (
    <div className="px-4 py-3">
      <div className="flex items-center justify-between mb-3">
        <span className="text-[10px] text-stone-400">
          {data ? `${data.nodes.length} 个节点` : ''}
        </span>
        <button
          onClick={handleAnalyze}
          disabled={loading}
          className="text-[10px] text-fuchsia-600 hover:text-fuchsia-800 font-medium transition disabled:opacity-50"
        >
          {loading ? '分析中...' : '重新分析'}
        </button>
      </div>

      {loading && !data ? (
        <div className="flex flex-col items-center justify-center py-12 text-stone-400">
          <Loader2 size={24} className="animate-spin mb-3" />
          <span className="text-xs">正在分析情节结构...</span>
        </div>
      ) : data ? (
        <>
          {data.summary && (
            <div className="mb-4 px-3 py-2 rounded-lg bg-fuchsia-50">
              <p className="text-[11px] text-fuchsia-800">{data.summary}</p>
            </div>
          )}
          <div className="flex items-center gap-3 mb-4 flex-wrap">
            {Object.entries(TYPE_LABELS).map(([type, label]) => {
              const colors = TYPE_COLORS[type];
              return (
                <span key={type} className="flex items-center gap-1 text-[9px] text-stone-500">
                  <span className={`w-2 h-2 rounded-full ${colors.dot}`} />
                  {label}
                </span>
              );
            })}
          </div>
          {data.nodes.length > 0 ? (
            <>
              <MindmapGraph nodes={data.nodes} selectedId={selectedNodeId} onSelect={setSelectedNodeId} svgRef={svgRef} />
              {selectedNode && <NodeDetailCard node={selectedNode} allNodes={data.nodes} />}
            </>
          ) : (
            <div className="flex flex-col items-center justify-center py-8 text-center">
              <AlertCircle size={20} className="text-stone-300 mb-2" />
              <p className="text-xs text-stone-400">未识别到情节节点</p>
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

// ─── 情节脑图 SVG ─────────────────────────────────────

function MindmapGraph({
  nodes,
  selectedId,
  onSelect,
  svgRef,
}: {
  nodes: MindmapNode[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  svgRef: React.RefObject<SVGSVGElement | null>;
}) {
  const width = 300;
  const nodeH = 40;
  const nodeW = 120;
  const gapY = 12;

  const typeOrder = ['foreshadow', 'conflict', 'turning_point', 'motivation'];
  const groups = typeOrder.map((type) => ({ type, nodes: nodes.filter((n) => n.type === type) }));

  const positions = new Map<string, { x: number; y: number }>();
  let currentY = 20;
  for (const group of groups) {
    const colX = 150;
    for (const node of group.nodes) {
      positions.set(node.id, { x: colX, y: currentY });
      currentY += nodeH + gapY;
    }
  }

  const realHeight = Math.max(currentY, 100);
  const edges: { from: { x: number; y: number }; to: { x: number; y: number } }[] = [];
  for (const node of nodes) {
    const from = positions.get(node.id);
    if (!from) continue;
    for (const connId of node.connections) {
      const to = positions.get(connId);
      if (to) edges.push({ from: { x: from.x, y: from.y + nodeH / 2 }, to: { x: to.x, y: to.y - nodeH / 2 } });
    }
  }

  return (
    <div className="rounded-xl border border-stone-200 overflow-hidden mb-3">
      <svg ref={svgRef} viewBox={`0 0 ${width} ${realHeight}`} className="w-full" style={{ height: Math.min(realHeight, 400) }}>
        {edges.map((edge, i) => (
          <line key={i} x1={edge.from.x} y1={edge.from.y} x2={edge.to.x} y2={edge.to.y} stroke="#d1d5db" strokeWidth={1.2} strokeDasharray="4,3" />
        ))}
        {nodes.map((node) => {
          const pos = positions.get(node.id);
          if (!pos) return null;
          const colors = TYPE_COLORS[node.type] || TYPE_COLORS.conflict;
          const isSelected = selectedId === node.id;
          return (
            <g key={node.id} onClick={() => onSelect(node.id)} className="cursor-pointer">
              <rect x={pos.x - nodeW / 2} y={pos.y - nodeH / 2} width={nodeW} height={nodeH} rx={8} fill="white" stroke={isSelected ? '#7c3aed' : '#e5e7eb'} strokeWidth={isSelected ? 2 : 1} />
              <circle cx={pos.x - nodeW / 2 + 12} cy={pos.y} r={3} className={colors.dot} />
              <text x={pos.x + 4} y={pos.y + 4} fontSize={10} fill="#374151" textAnchor="middle" className="pointer-events-none select-none">
                {node.label.length > 8 ? node.label.slice(0, 8) + '…' : node.label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function NodeDetailCard({ node, allNodes }: { node: MindmapNode; allNodes: MindmapNode[] }) {
  const colors = TYPE_COLORS[node.type] || TYPE_COLORS.conflict;
  const connectedNodes = allNodes.filter((n) => node.connections.includes(n.id));

  return (
    <div className={`rounded-xl border p-3 ${colors.border} ${colors.bg}`}>
      <div className="flex items-center gap-2 mb-2">
        <span className={`w-2 h-2 rounded-full ${colors.dot}`} />
        <span className={`text-[11px] font-semibold ${colors.text}`}>{TYPE_LABELS[node.type] || node.type}</span>
        <span className="text-[9px] text-stone-400 ml-auto">第{node.chapter_index + 1}章</span>
      </div>
      <p className="text-xs font-medium text-stone-800 mb-1">{node.label}</p>
      <p className="text-[11px] text-stone-600 leading-relaxed">{node.description}</p>
      {node.characters.length > 0 && (
        <div className="mt-2 flex items-center gap-1 flex-wrap">
          <Users size={10} className="text-stone-400 shrink-0" />
          {node.characters.map((name) => (
            <span key={name} className="text-[9px] text-stone-500 bg-white/60 px-1.5 py-0.5 rounded">{name}</span>
          ))}
        </div>
      )}
      {connectedNodes.length > 0 && (
        <div className="mt-2 pt-2 border-t border-stone-200/60">
          <span className="text-[9px] text-stone-400">关联节点：</span>
          <div className="mt-1 space-y-1">
            {connectedNodes.map((cn) => {
              const cnColors = TYPE_COLORS[cn.type] || TYPE_COLORS.conflict;
              return (
                <div key={cn.id} className="flex items-center gap-1.5 text-[10px]">
                  <ArrowRight size={9} className="text-stone-400 shrink-0" />
                  <span className={`w-1.5 h-1.5 rounded-full ${cnColors.dot}`} />
                  <span className="text-stone-600">{cn.label}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

// ═══════════════════════════════════════════════════════
// Tab 2: 知识图谱（力导向图可视化）
// ═══════════════════════════════════════════════════════

interface GraphNode {
  id: string;
  name: string;
  type: string;
  summary: string;
}

interface GraphEdge {
  source: string;
  target: string;
  fact: string;
}

function GraphTab({ storyId }: { storyId: number }) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);

  const fetchGraph = useCallback(async () => {
    setLoading(true);
    try {
      const { characters } = await listGraphCharacters(storyId);
      const graphNodes: GraphNode[] = (characters || []).map((c: GraphCharacter) => ({
        id: c.uuid || c.name,
        name: c.name,
        type: c.labels?.[0] || 'Entity',
        summary: c.summary || '',
      }));
      setNodes(graphNodes);

      // 拉取关系
      const { searchStoryGraph } = await import('../../lib/api/stories');
      const graphData = await searchStoryGraph(storyId, '关系 人物 势力') as { edges?: any[] };
      const graphEdges: GraphEdge[] = (graphData?.edges || []).map((e: any) => ({
        source: e.source_node_name || e.source_node_uuid || '',
        target: e.target_node_name || e.target_node_uuid || '',
        fact: e.fact || e.name || '',
      })).filter((e: GraphEdge) => e.source && e.target);
      setEdges(graphEdges);

      if (graphNodes.length === 0) {
        toast.info('图谱暂无数据，请先构建知识图谱');
      }
    } catch (err: any) {
      toast.error('图谱加载失败', { description: err?.message || '未知错误' });
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    fetchGraph();
  }, [fetchGraph]);

  if (loading && nodes.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-stone-400">
        <Loader2 size={24} className="animate-spin mb-3" />
        <span className="text-xs">正在加载知识图谱...</span>
      </div>
    );
  }

  if (nodes.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
        <Network size={32} className="text-emerald-300 mb-4" />
        <p className="text-xs text-stone-500 leading-relaxed mb-4">
          从知识图谱中提取角色、势力、地点等实体<br />
          构建实体关系网络图
        </p>
        <button
          onClick={fetchGraph}
          className="h-9 px-5 rounded-lg bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700 transition flex items-center gap-1.5"
        >
          <RefreshCw size={12} />
          加载图谱
        </button>
      </div>
    );
  }

  return (
    <div className="px-4 py-3">
      <div className="flex items-center justify-between mb-3">
        <span className="text-[10px] text-stone-400">{nodes.length} 个实体, {edges.length} 条关系</span>
        <button
          onClick={fetchGraph}
          disabled={loading}
          className="text-[10px] text-emerald-600 hover:text-emerald-800 font-medium transition disabled:opacity-50"
        >
          {loading ? '加载中...' : '刷新'}
        </button>
      </div>

      {/* 图例 */}
      <div className="flex items-center gap-2 mb-3 flex-wrap">
        {Object.entries(GRAPH_NODE_COLORS).filter(([type]) => nodes.some(n => n.type === type)).map(([type, color]) => (
          <span key={type} className="flex items-center gap-1 text-[9px] text-stone-500">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: color }} />
            {type}
          </span>
        ))}
      </div>

      <ForceGraph nodes={nodes} edges={edges} selectedNode={selectedNode} onSelect={setSelectedNode} svgRef={svgRef} />

      {/* 选中节点详情 */}
      {selectedNode && (
        <div className="mt-3 rounded-xl border border-stone-200 p-3 bg-white">
          <div className="flex items-center gap-2 mb-2">
            <span className="w-3 h-3 rounded-full" style={{ backgroundColor: GRAPH_NODE_COLORS[selectedNode.type] || GRAPH_NODE_COLORS.Entity }} />
            <span className="text-xs font-semibold text-stone-800">{selectedNode.name}</span>
            <span className="text-[9px] text-stone-400">{selectedNode.type}</span>
          </div>
          {selectedNode.summary && <p className="text-[11px] text-stone-600 leading-relaxed">{selectedNode.summary}</p>}
          {/* 关联关系 */}
          {edges.filter(e => e.source === selectedNode.name || e.target === selectedNode.name).length > 0 && (
            <div className="mt-2 pt-2 border-t border-stone-100">
              <span className="text-[9px] text-stone-400">关联关系：</span>
              <div className="mt-1 space-y-1">
                {edges.filter(e => e.source === selectedNode.name || e.target === selectedNode.name).slice(0, 8).map((e, i) => (
                  <div key={i} className="text-[10px] text-stone-600">
                    <span className="font-medium">{e.source}</span>
                    <span className="text-stone-400"> → </span>
                    <span className="font-medium">{e.target}</span>
                    {e.fact && <span className="text-stone-400">：{e.fact.length > 40 ? e.fact.slice(0, 40) + '…' : e.fact}</span>}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ─── 简易力导向图 ─────────────────────────────────────

function ForceGraph({
  nodes,
  edges,
  selectedNode,
  onSelect,
  svgRef,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNode: GraphNode | null;
  onSelect: (node: GraphNode) => void;
  svgRef: React.RefObject<SVGSVGElement | null>;
}) {
  const WIDTH = 300;
  const HEIGHT = Math.max(300, nodes.length * 18);
  const R = 14;

  // 简单布局：按类型分组，用圆形排列
  const positions = new Map<string, { x: number; y: number }>();
  const typeGroups = new Map<string, GraphNode[]>();
  for (const n of nodes) {
    const list = typeGroups.get(n.type) || [];
    list.push(n);
    typeGroups.set(n.type, list);
  }

  const types = Array.from(typeGroups.keys());
  const centerX = WIDTH / 2;
  const centerY = HEIGHT / 2;
  const groupRadius = Math.min(WIDTH, HEIGHT) * 0.32;

  types.forEach((type, typeIdx) => {
    const groupNodes = typeGroups.get(type) || [];
    const angleBase = (2 * Math.PI * typeIdx) / types.length - Math.PI / 2;
    const groupCenter = {
      x: centerX + groupRadius * Math.cos(angleBase),
      y: centerY + groupRadius * Math.sin(angleBase),
    };
    const subRadius = Math.min(groupNodes.length * R * 0.8, 50);
    groupNodes.forEach((n, i) => {
      const angle = (2 * Math.PI * i) / groupNodes.length;
      positions.set(n.id, {
        x: groupCenter.x + subRadius * Math.cos(angle),
        y: groupCenter.y + subRadius * Math.sin(angle),
      });
    });
  });

  // 建立name→id映射
  const nameToId = new Map<string, string>();
  for (const n of nodes) nameToId.set(n.name, n.id);

  return (
    <div className="rounded-xl border border-stone-200 overflow-hidden mb-3">
      <svg ref={svgRef} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="w-full" style={{ height: Math.min(HEIGHT, 400) }}>
        {/* 边 */}
        {edges.map((e, i) => {
          const srcId = nameToId.get(e.source);
          const tgtId = nameToId.get(e.target);
          const from = srcId ? positions.get(srcId) : undefined;
          const to = tgtId ? positions.get(tgtId) : undefined;
          if (!from || !to) return null;
          return (
            <line key={i} x1={from.x} y1={from.y} x2={to.x} y2={to.y} stroke="#d1d5db" strokeWidth={0.8} opacity={0.6} />
          );
        })}
        {/* 节点 */}
        {nodes.map((n) => {
          const pos = positions.get(n.id);
          if (!pos) return null;
          const color = GRAPH_NODE_COLORS[n.type] || GRAPH_NODE_COLORS.Entity;
          const isSelected = selectedNode?.id === n.id;
          return (
            <g key={n.id} onClick={() => onSelect(n)} className="cursor-pointer">
              <circle cx={pos.x} cy={pos.y} r={isSelected ? R + 3 : R} fill={color} fillOpacity={0.15} stroke={isSelected ? color : '#e5e7eb'} strokeWidth={isSelected ? 2 : 1} />
              <text x={pos.x} y={pos.y + 3} fontSize={8} fill="#374151" textAnchor="middle" className="pointer-events-none select-none">
                {n.name.length > 4 ? n.name.slice(0, 4) + '…' : n.name}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
