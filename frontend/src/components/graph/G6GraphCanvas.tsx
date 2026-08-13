/**
 * G6 关系网络画布（替换手搓 SVG 版）。
 *
 * - 力导向布局（gforce，G6 v5 内置）
 * - 节点大小 = 度数（关系数，来自 /graph-insight），一眼看出核心角色
 * - 节点颜色 = 实体类型（角色/地点/势力/事件/伏笔…）
 * - 支持：拖拽/缩放/点击选中/悬停高亮/路径高亮
 */
import { useEffect, useRef } from 'react';
import { Graph } from '@antv/g6';
import type { GraphData, NodeData, EdgeData, IEvent } from '@antv/g6';

export interface G6GraphNode {
  id: string;
  name: string;
  group: string;
  summary: string;
  degree: number;
}

export interface G6GraphEdge {
  source: string;
  target: string;
  fact: string;
  relationType: string;
  valid: boolean;
}

// H11：同节点对间可能有多条边（不同 fact），ID 含 relationType+fact 区分，
// 避免 source->target 碰撞导致 G6 静默丢弃。纯内容派生，数据 effect 与状态 effect 共用。
function edgeId(e: Pick<G6GraphEdge, 'source' | 'target' | 'relationType' | 'fact'>): string {
  return `${e.source}->${e.target}#${e.relationType}|${e.fact}`;
}

const NODE_COLORS: Record<string, string> = {
  Character: '#0f766e',
  Person: '#0f766e',
  Location: '#15803d',
  Faction: '#b45309',
  Event: '#c2410c',
  Foreshadowing: '#2563eb',
  Item: '#be185d',
  Other: '#78716c',
};

// 关系类型中文名（连线标签治理：英文 RELATES_TO → 中文）
const RELATION_LABELS: Record<string, string> = {
  RELATES_TO: '关联',
  LIVES_IN: '居住',
  PARTICIPATES: '参与',
  BELONGS_TO: '从属',
  OCCURS_AT: '发生于',
  FORESHADOWED_BY: '伏笔关联',
  MENTIONS: '提及',
};

// 关系类型颜色（治理杂乱：类型即颜色，一眼区分）
const EDGE_COLORS: Record<string, string> = {
  RELATES_TO: '#94a3b8',
  LIVES_IN: '#0ea5e9',
  PARTICIPATES: '#f59e0b',
  BELONGS_TO: '#8b5cf6',
  OCCURS_AT: '#10b981',
  FORESHADOWED_BY: '#f43f5e',
};

export function translateRelation(type: string) {
  return RELATION_LABELS[type] ?? type;
}

const DEGREE_MIN = 14;
const DEGREE_MAX = 34;

function nodeSize(degree: number) {
  return Math.min(DEGREE_MAX, Math.max(DEGREE_MIN, 12 + degree * 3));
}

interface Props {
  nodes: G6GraphNode[];
  edges: G6GraphEdge[];
  selectedName: string | null;
  /** 高亮路径上的节点名（两人关系链查询） */
  pathNodes?: Set<string> | null;
  /** force=力导向全图；radial=以选中节点为中心的放射脑图 */
  layoutType?: 'force' | 'radial';
  onSelect: (name: string) => void;
}

export default function G6GraphCanvas({ nodes, edges, selectedName, pathNodes, layoutType = 'force', onSelect }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<Graph | null>(null);
  const selectedRef = useRef<string | null>(selectedName);
  selectedRef.current = selectedName;
  const pathRef = useRef<Set<string> | null>(pathNodes);
  pathRef.current = pathNodes;

  // 创建/销毁 Graph
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const graph = new Graph({
      container: el,
      autoResize: true,
      node: {
        style: {
          size: (d: NodeData) => nodeSize((d.data as { degree?: number })?.degree ?? 0),
          fill: (d: NodeData) => {
            const group = (d.data as { group?: string })?.group ?? 'Other';
            return NODE_COLORS[group] ?? NODE_COLORS.Other;
          },
          stroke: '#ffffff',
          lineWidth: 2,
          labelText: (d: NodeData) => (d.data as { name?: string })?.name ?? d.id,
          labelPlacement: 'bottom',
          labelFontSize: 11,
          labelFill: '#334155',
          labelFontWeight: 500,
        },
        state: {
          selected: {
            fill: '#f59e0b',
            stroke: '#d97706',
            lineWidth: 3,
            labelFontWeight: 700,
          },
          hover: {
            fill: '#34d399',
            stroke: '#059669',
          },
          dimmed: { opacity: 0.15 },
        },
      },
      edge: {
        style: {
          // 按关系类型着色（治理杂乱：类型即颜色，一眼区分）
          stroke: (d: EdgeData) => EDGE_COLORS[(d.data as { relationType?: string })?.relationType ?? ''] ?? '#cbd5e1',
          lineWidth: 1,
          endArrow: false,
          // 默认不显示连线标签（149 条线全带标签会挤成一团）；
          // 悬停/聚焦的边通过 active 状态显示中文关系名
          labelText: '',
          labelFontSize: 9,
          labelFill: '#475569',
          labelBackground: true,
          labelBackgroundFill: '#ffffff',
        },
        state: {
          active: {
            stroke: '#f59e0b',
            lineWidth: 2.5,
            labelText: (d: EdgeData) => translateRelation((d.data as { relationType?: string })?.relationType ?? ''),
          },
          dimmed: { opacity: 0.08 },
        },
      },
      layout: {
        type: 'force',
        // 布局更分散（治理杂乱：线距拉大减少重叠）
        linkDistance: 180,
        nodeStrength: -180,
        preventOverlap: true,
        manyBody: true,
        // 治理「一直动」：非动画模式一次收敛 + 限制迭代 + 移动阈值
        animation: false,
        maxIteration: 300,
        minMovement: 0.5,
      },
      behaviors: ['drag-canvas', 'zoom-canvas', 'drag-element', 'click-select', 'hover-activate'],
    });

    // radial 模式初始布局
    if (layoutType === 'radial') {
      graph.setLayout({ type: 'radial', unitRadius: 130, linkDistance: 130, animation: false });
    }

    graphRef.current = graph;
    return () => {
      graph.destroy();
      graphRef.current = null;
    };
  }, []);

  // 数据变化 → setData + render
  useEffect(() => {
    const graph = graphRef.current;
    if (!graph) return;

    const data: GraphData = {
      nodes: nodes.map((n) => ({
        id: n.name,
        data: { name: n.name, group: n.group, summary: n.summary, degree: n.degree },
      })),
      edges: edges
        .filter((e) => e.valid)
        .map((e) => ({
          id: edgeId(e),
          source: e.source,
          target: e.target,
          data: { relationType: e.relationType, fact: e.fact },
        })),
    };
    graph.setData(data);
    void graph.render();
  }, [nodes, edges]);

  // 布局切换（force ↔ radial）：setLayout + 重新布局
  useEffect(() => {
    const graph = graphRef.current;
    if (!graph || !graph.rendered) return;
    if (layoutType === 'radial') {
      graph.setLayout({ type: 'radial', unitRadius: 130, linkDistance: 130, animation: false });
    } else {
      graph.setLayout({
        type: 'force',
        linkDistance: 180,
        nodeStrength: -180,
        preventOverlap: true,
        manyBody: true,
        animation: false,
        maxIteration: 300,
        minMovement: 0.5,
      });
    }
    void graph.layout();
  }, [layoutType]);

  // 选中/路径状态更新
  useEffect(() => {
    const graph = graphRef.current;
    if (!graph || !graph.rendered) return;

    const selected = selectedRef.current;
    const path = pathRef.current;

    const edgeIds = edges.map((e) => edgeId(e));
    const nodeIds = nodes.map((n) => n.name);

    // 批量重置所有状态（G6 v5 无 'all' 选择器，用 Record 批量形式）
    const resetMap: Record<string, string[]> = {};
    [...nodeIds, ...edgeIds].forEach((id) => { resetMap[id] = []; });
    void graph.setElementState(resetMap);

    if (selected) {
      // 高亮选中节点及其邻接
      const neighborNames = new Set<string>([selected]);
      edges.forEach((e) => {
        if (e.source === selected) neighborNames.add(e.target);
        if (e.target === selected) neighborNames.add(e.source);
      });
      const nodeStates: Record<string, string[]> = {};
      nodeIds.forEach((name) => {
        if (name === selected) nodeStates[name] = ['selected'];
        else if (!neighborNames.has(name)) nodeStates[name] = ['dimmed'];
        else nodeStates[name] = [];
      });
      const edgeStates: Record<string, string[]> = {};
      edges.forEach((e) => {
        const id = edgeId(e);
        if (e.source === selected || e.target === selected) edgeStates[id] = ['active'];
        else if (!(neighborNames.has(e.source) && neighborNames.has(e.target))) edgeStates[id] = ['dimmed'];
        else edgeStates[id] = [];
      });
      void graph.setElementState({ ...nodeStates, ...edgeStates });
    } else if (path && path.size > 0) {
      // 路径高亮：路径上的节点/边高亮，其余变暗
      const nodeStates: Record<string, string[]> = {};
      nodeIds.forEach((name) => {
        nodeStates[name] = path.has(name) ? ['selected'] : ['dimmed'];
      });
      const edgeStates: Record<string, string[]> = {};
      edges.forEach((e) => {
        const id = edgeId(e);
        edgeStates[id] = path.has(e.source) && path.has(e.target) ? ['active'] : ['dimmed'];
      });
      void graph.setElementState({ ...nodeStates, ...edgeStates });
    }
  }, [selectedName, pathNodes, nodes, edges]);

  // 节点点击 → 通知外部（node 事件 target 为节点元素，id 即节点 id）
  useEffect(() => {
    const graph = graphRef.current;
    if (!graph) return;
    const handler = (evt: IEvent) => {
      const id = (evt as { target?: { id?: string } }).target?.id;
      if (id) onSelect(id);
    };
    const canvasHandler = (evt: IEvent) => {
      // 点空白处 → 取消聚焦/选中（退出）
      if ((evt as { targetType?: string }).targetType === 'canvas') {
        onSelect('');
      }
    };
    graph.on('node:click', handler);
    graph.on('canvas:click', canvasHandler);
    return () => {
      graph.off('node:click', handler);
      graph.off('canvas:click', canvasHandler);
    };
  }, [onSelect]);

  return <div ref={containerRef} className="h-full w-full" />;
}
