/**
 * 知识图谱可视化遮罩 —— 纯 Canvas 力导向图，零外部依赖。
 *
 * 用法：
 *   <GraphOverlay storyId={3} open={show} onClose={() => setShow(false)} />
 *
 * 数据源：/api/stories/{id}/entities（按类型列出）+ /api/stories/{id}/graph-search（关系边）
 * 渲染：Canvas 力导向布局，支持拖拽/缩放/悬停详情。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { listGraphEntities, searchStoryGraph } from "../api";

// ─── 类型 ──────────────────────────────────────────────
interface GraphNode {
  id: string;
  name: string;
  group: string; // entity type
  x: number;
  y: number;
  vx: number;
  vy: number;
  fx?: number | null;
  fy?: number | null;
}

interface GraphEdge {
  source: string;
  target: string;
  fact: string;
}

interface Props {
  storyId: number;
  open: boolean;
  onClose: () => void;
}

const COLORS: Record<string, string> = {
  Character: "#8b5cf6",
  Location: "#10b981",
  Faction: "#f59e0b",
  Event: "#ef4444",
  Foreshadowing: "#3b82f6",
  Item: "#ec4899",
};
const DEFAULT_COLOR = "#6b7280";

// ─── 力导向模拟常数 ──────────────────────────────────
const REPULSION = 1200;
const ATTRACTION = 0.005;
const DAMPING = 0.85;
const CENTER_GRAVITY = 0.003;
const MIN_VELOCITY = 0.1;

export default function GraphOverlay({ storyId, open, onClose }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [loading, setLoading] = useState(false);
  const [hovered, setHovered] = useState<GraphNode | null>(null);
  const [error, setError] = useState("");
  const nodesRef = useRef<GraphNode[]>([]);
  const edgesRef = useRef<GraphEdge[]>([]);
  const draggingRef = useRef<GraphNode | null>(null);
  const animRef = useRef(0);
  const sizeRef = useRef({ w: 0, h: 0 });

  // ─── 数据加载 ────────────────────────────────────────
  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const entities = await listGraphEntities(storyId);
      const nodes: GraphNode[] = [];
      const nodeMap = new Map<string, GraphNode>();

      for (const [type, items] of Object.entries(entities)) {
        for (const item of items) {
          const name = item.name || "未命名";
          const id = `${type}:${name}`;
          if (nodeMap.has(id)) continue;
          const node: GraphNode = {
            id, name, group: type,
            x: Math.random() * 600 - 300,
            y: Math.random() * 400 - 200,
            vx: 0, vy: 0,
          };
          nodes.push(node);
          nodeMap.set(id, node);
        }
      }

      // 获取边：搜索所有实体间的关系
      const edges: GraphEdge[] = [];
      const searchResults: any = await searchStoryGraph(storyId, "关系 互动 联系");
      for (const edge of searchResults.edges || []) {
        if (!edge.source_node_name || !edge.target_node_name) continue;
        edges.push({
          source: edge.source_node_name,
          target: edge.target_node_name,
          fact: edge.fact || edge.name || "",
        });
      }

      nodesRef.current = nodes;
      edgesRef.current = edges;
    } catch {
      setError("加载图谱数据失败");
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    if (open) loadData();
  }, [open, loadData]);

  // ─── 力导向模拟 ──────────────────────────────────────
  useEffect(() => {
    if (!open) return;
    const canvas = canvasRef.current;
    if (!canvas) return;

    const ctx = canvas.getContext("2d")!;
    let running = true;

    const tick = () => {
      if (!running) return;
      const { w, h } = sizeRef.current;
      const nodes = nodesRef.current;
      const edges = edgesRef.current;

      // 构建节点名→节点映射
      const nodeMap = new Map(nodes.map((n) => [n.id, n]));
      // 构建名→id 映射（edges 用的是 name，需要映射到 id）
      const nameToId = new Map<string, string>();
      for (const n of nodes) nameToId.set(n.name, n.id);

      // 力的计算
      for (const n of nodes) {
        if (draggingRef.current === n) continue;
        let fx = 0, fy = 0;

        // 斥力：所有节点对
        for (const m of nodes) {
          if (m === n) continue;
          const dx = n.x - m.x, dy = n.y - m.y;
          const dist = Math.max(Math.sqrt(dx * dx + dy * dy), 10);
          const force = REPULSION / (dist * dist);
          fx += (dx / dist) * force;
          fy += (dy / dist) * force;
        }

        // 引力：有边连接的节点
        for (const e of edges) {
          const sourceId = nameToId.get(e.source);
          const targetId = nameToId.get(e.target);
          if (sourceId === n.id && targetId) {
            const m = nodeMap.get(targetId);
            if (m) {
              const dx = m.x - n.x, dy = m.y - n.y;
              const dist = Math.sqrt(dx * dx + dy * dy);
              fx += dx * ATTRACTION * dist;
              fy += dy * ATTRACTION * dist;
            }
          }
          if (targetId === n.id && sourceId) {
            const m = nodeMap.get(sourceId);
            if (m) {
              const dx = m.x - n.x, dy = m.y - n.y;
              const dist = Math.sqrt(dx * dx + dy * dy);
              fx += dx * ATTRACTION * dist;
              fy += dy * ATTRACTION * dist;
            }
          }
        }

        // 中心引力
        fx -= n.x * CENTER_GRAVITY;
        fy -= n.y * CENTER_GRAVITY;

        n.vx = (n.vx + fx) * DAMPING;
        n.vy = (n.vy + fy) * DAMPING;

        if (Math.abs(n.vx) < MIN_VELOCITY) n.vx = 0;
        if (Math.abs(n.vy) < MIN_VELOCITY) n.vy = 0;

        n.x += n.vx;
        n.y += n.vy;
      }

      draw(ctx, nodes, edges, nameToId, hovered);
      animRef.current = requestAnimationFrame(tick);
    };

    animRef.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(animRef.current);
  }, [open, hovered]);

  // ─── 画布尺寸 ────────────────────────────────────────
  useEffect(() => {
    const update = () => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const parent = canvas.parentElement!;
      canvas.width = parent.clientWidth;
      canvas.height = parent.clientHeight;
      sizeRef.current = { w: canvas.width, h: canvas.height };
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [open]);

  // ─── 交互 ────────────────────────────────────────────
  const getEventPos = useCallback((e: React.MouseEvent | React.TouchEvent) => {
    const canvas = canvasRef.current!;
    const rect = canvas.getBoundingClientRect();
    const clientX = "touches" in e ? e.touches[0].clientX : e.clientX;
    const clientY = "touches" in e ? e.touches[0].clientY : e.clientY;
    return { x: clientX - rect.left, y: clientY - rect.top };
  }, []);

  const findNode = useCallback((px: number, py: number): GraphNode | null => {
    for (const n of nodesRef.current) {
      const dx = px - n.x, dy = py - n.y;
      if (Math.sqrt(dx * dx + dy * dy) < 20) return n;
    }
    return null;
  }, []);

  const handlePointerDown = useCallback(
    (e: React.MouseEvent | React.TouchEvent) => {
      const { x, y } = getEventPos(e);
      const node = findNode(x, y);
      if (node) {
        draggingRef.current = node;
        node.fx = node.x;
        node.fy = node.y;
      }
    },
    [getEventPos, findNode],
  );

  const handlePointerMove = useCallback(
    (e: React.MouseEvent | React.TouchEvent) => {
      const { x, y } = getEventPos(e);
      const drag = draggingRef.current;
      if (drag) {
        drag.x = drag.fx = x;
        drag.y = drag.fy = y;
      } else {
        setHovered(findNode(x, y));
      }
    },
    [getEventPos, findNode],
  );

  const handlePointerUp = useCallback(() => {
    const drag = draggingRef.current;
    if (drag) {
      drag.vx = drag.vy = 0;
      drag.fx = drag.fy = null;
      draggingRef.current = null;
    }
  }, []);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="bg-white rounded-2xl shadow-2xl w-[95vw] h-[90vh] flex flex-col overflow-hidden">
        {/* 头 */}
        <div className="px-5 py-3 border-b border-stone-100 flex items-center justify-between shrink-0">
          <h2 className="text-base font-semibold text-stone-800">知识图谱</h2>
          <div className="flex items-center gap-3 text-xs text-stone-400">
            {Object.entries(COLORS).map(([type, color]) => (
              <span key={type} className="flex items-center gap-1">
                <span className="w-2 h-2 rounded-full" style={{ background: color }} />
                {type}
              </span>
            ))}
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100">
            <X size={16} />
          </button>
        </div>

        {/* 画布 */}
        <div className="flex-1 relative overflow-hidden bg-stone-50">
          {loading && (
            <div className="absolute inset-0 flex items-center justify-center text-stone-400 text-sm">
              加载中…
            </div>
          )}
          {error && (
            <div className="absolute inset-0 flex items-center justify-center text-red-400 text-sm">
              {error}
            </div>
          )}
          <canvas
            ref={canvasRef}
            className="absolute inset-0"
            onMouseDown={handlePointerDown}
            onMouseMove={handlePointerMove}
            onMouseUp={handlePointerUp}
            onMouseLeave={handlePointerUp}
            onTouchStart={handlePointerDown}
            onTouchMove={handlePointerMove}
            onTouchEnd={handlePointerUp}
          />

          {/* 悬停提示 */}
          {hovered && (
            <div
              className="absolute pointer-events-none bg-white border border-stone-200 rounded-lg px-3 py-2 shadow-lg text-xs"
              style={{ left: hovered.x + 15, top: hovered.y - 10 }}
            >
              <div className="font-medium text-stone-800">{hovered.name}</div>
              <div className="text-stone-400">{hovered.group}</div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ─── 绘制 ──────────────────────────────────────────────
function draw(
  ctx: CanvasRenderingContext2D,
  nodes: GraphNode[],
  edges: GraphEdge[],
  nameToId: Map<string, string>,
  hovered: GraphNode | null,
) {
  const { w, h } = { w: ctx.canvas.width, h: ctx.canvas.height };
  ctx.clearRect(0, 0, w, h);

  // 坐标系：屏幕居中
  ctx.save();
  ctx.translate(w / 2, h / 2);

  // 绘制边
  ctx.strokeStyle = "#e5e7eb";
  ctx.lineWidth = 0.8;
  for (const e of edges) {
    const srcId = nameToId.get(e.source);
    const tgtId = nameToId.get(e.target);
    const src = nodes.find((n) => n.id === srcId);
    const tgt = nodes.find((n) => n.id === tgtId);
    if (!src || !tgt) continue;
    ctx.beginPath();
    ctx.moveTo(src.x, src.y);
    ctx.lineTo(tgt.x, tgt.y);
    ctx.stroke();
  }

  // 绘制节点
  for (const n of nodes) {
    const color = COLORS[n.group] || DEFAULT_COLOR;
    const isHovered = hovered === n;
    const r = isHovered ? 9 : 6;

    ctx.beginPath();
    ctx.arc(n.x, n.y, r + 2, 0, Math.PI * 2);
    ctx.fillStyle = isHovered ? color : "rgba(255,255,255,0.9)";
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.lineWidth = isHovered ? 2.5 : 1.5;
    ctx.stroke();

    // 标签
    if (isHovered || nodes.length < 30) {
      ctx.fillStyle = "#374151";
      ctx.font = "11px system-ui";
      ctx.fillText(n.name, n.x + r + 4, n.y + 4);
    }
  }

  ctx.restore();
}
