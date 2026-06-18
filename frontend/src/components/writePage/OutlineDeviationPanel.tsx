/**
 * 大纲偏离程度面板。
 *
 * 包含三个核心功能：
 * 1. 大纲导入/编辑 — 点击即弹出导入框，支持粘贴大纲文本或基于故事信息自动生成
 * 2. 偏离检测 — 调用后端 LLM 分析当前章节内容与大纲的偏离程度
 * 3. 偏离历史折线图 — 展示历次检测的偏离分数趋势，带有风险阈值区间
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileText,
  Info,
  ListTree,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  checkDeviation,
  generateOutline,
  getOutline,
  saveOutline,
  type DeviationResult,
  type OutlineNode,
} from '../../api';

interface Props {
  storyId: number;
  storyTitle: string;
  storyDescription?: string;
  storyGenre?: string;
  storyEra?: string;
  /** 获取当前章节的纯文本内容（由 WritePage 注入） */
  getChapterContent: () => string;
}

/** 一次检测记录，存储到 localStorage */
interface DeviationRecord {
  timestamp: number;
  score: number;
  status: DeviationResult['status'];
  summary: string;
}

const LS_HISTORY_PREFIX = 'lazilynovel.deviation_history.';

const STATUS_LABELS: Record<string, string> = {
  on_track: '紧贴大纲',
  slight_deviation: '轻微偏离',
  major_deviation: '严重偏离',
};

const STATUS_COLORS: Record<string, string> = {
  on_track: 'bg-emerald-500',
  slight_deviation: 'bg-amber-500',
  major_deviation: 'bg-red-500',
};

const STATUS_TEXT_COLORS: Record<string, string> = {
  on_track: 'text-emerald-600',
  slight_deviation: 'text-amber-600',
  major_deviation: 'text-red-600',
};

const STATUS_BG_COLORS: Record<string, string> = {
  on_track: 'bg-emerald-50',
  slight_deviation: 'bg-amber-50',
  major_deviation: 'bg-red-50',
};

export default function OutlineDeviationPanel({
  storyId,
  storyTitle,
  storyDescription,
  storyGenre,
  storyEra,
  getChapterContent,
}: Props) {
  const [outlineNodes, setOutlineNodes] = useState<OutlineNode[]>([]);
  const [outlineLoading, setOutlineLoading] = useState(true);
  const [showImportDialog, setShowImportDialog] = useState(false);

  // 偏离检测
  const [checking, setChecking] = useState(false);
  const [lastResult, setLastResult] = useState<DeviationResult | null>(null);
  const [history, setHistory] = useState<DeviationRecord[]>([]);

  // 大纲编辑
  const [editingText, setEditingText] = useState('');
  const [generating, setGenerating] = useState(false);
  const [showOutlineDetail, setShowOutlineDetail] = useState(false);
  const [animatingScore, setAnimatingScore] = useState(false);

  // 加载大纲
  const loadOutline = useCallback(async () => {
    setOutlineLoading(true);
    try {
      const res = await getOutline(storyId);
      setOutlineNodes(res.nodes || []);
    } catch {
      // 静默失败，无大纲
    } finally {
      setOutlineLoading(false);
    }
  }, [storyId]);

  // 加载历史
  const loadHistory = useCallback(() => {
    try {
      const raw = localStorage.getItem(LS_HISTORY_PREFIX + storyId);
      if (raw) {
        setHistory(JSON.parse(raw));
      }
    } catch {
      // ignore
    }
  }, [storyId]);

  useEffect(() => {
    loadOutline();
    loadHistory();
  }, [loadOutline, loadHistory]);

  // 保存历史
  const appendHistory = useCallback(
    (record: DeviationRecord) => {
      setHistory((prev) => {
        const next = [...prev, record].slice(-20); // 最多保留 20 条
        localStorage.setItem(LS_HISTORY_PREFIX + storyId, JSON.stringify(next));
        return next;
      });
    },
    [storyId],
  );

  // —— 大纲导入 ——
  const handleOpenImport = () => {
    // 如果已有大纲，预填编辑区域
    if (outlineNodes.length > 0) {
      const text = outlineNodes.map((n) => n.text).join('\n');
      setEditingText(text);
    } else {
      setEditingText('');
    }
    setShowImportDialog(true);
  };

  const handleSaveOutline = async () => {
    const lines = editingText
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length === 0) {
      toast.info('请输入至少一行大纲要点');
      return;
    }
    const nodes: OutlineNode[] = lines.map((text, i) => ({
      id: `n${i + 1}`,
      text,
      order: i,
      parentId: null,
    }));
    try {
      const res = await saveOutline(storyId, nodes);
      setOutlineNodes(res.nodes);
      setShowImportDialog(false);
      toast.success(`已保存 ${res.nodes.length} 条大纲要点`);
    } catch (err: unknown) {
      toast.error('保存大纲失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    }
  };

  const handleAutoGenerate = async () => {
    setGenerating(true);
    try {
      const res = await generateOutline(storyId, {
        title: storyTitle,
        description: storyDescription || '',
        genre: storyGenre || '',
        era: storyEra || '',
      });
      setOutlineNodes(res.nodes);
      setShowImportDialog(false);
      toast.success(`AI 已生成 ${res.nodes.length} 条大纲要点`);
    } catch (err: unknown) {
      toast.error('自动生成大纲失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    } finally {
      setGenerating(false);
    }
  };

  const handleDeleteOutline = async () => {
    try {
      await saveOutline(storyId, []);
      setOutlineNodes([]);
      setHistory([]);
      setLastResult(null);
      localStorage.removeItem(LS_HISTORY_PREFIX + storyId);
      toast.success('大纲已清除');
    } catch (err: unknown) {
      toast.error('清除大纲失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    }
  };

  // —— 偏离检测 ——
  const handleCheck = async () => {
    if (outlineNodes.length === 0) {
      toast.info('请先导入大纲，才能进行偏离检测');
      setShowImportDialog(true);
      return;
    }
    const content = getChapterContent();
    if (!content.trim()) {
      toast.info('当前章节还没有内容');
      return;
    }
    setChecking(true);
    try {
      const result = await checkDeviation(storyId, content);
      setLastResult(result);
      appendHistory({
        timestamp: Date.now(),
        score: result.score,
        status: result.status,
        summary: result.summary,
      });

      // 严重偏离时弹警告
      if (result.status === 'major_deviation') {
        toast.warning('⚠️ 严重偏离大纲', {
          description: result.summary,
          duration: 6000,
        });
      } else if (result.status === 'slight_deviation') {
        toast.info('轻微偏离大纲', {
          description: result.summary,
          duration: 3000,
        });
      }

      // 触发得分动画
      setAnimatingScore(true);
      setTimeout(() => setAnimatingScore(false), 800);
    } catch (err: unknown) {
      toast.error('偏离检测失败', {
        description: err instanceof Error ? err.message : '未知错误',
      });
    } finally {
      setChecking(false);
    }
  };

  const clearHistory = () => {
    setHistory([]);
    setLastResult(null);
    localStorage.removeItem(LS_HISTORY_PREFIX + storyId);
    toast.success('检测历史已清空');
  };

  // —— 状态判断 ——
  const hasOutline = outlineNodes.length > 0;
  const hasHistory = history.length > 1;
  const latestScore = lastResult?.score ?? (history.length > 0 ? history[history.length - 1].score : null);

  return (
    <div className="flex flex-col h-full">
      {/* ── 大纲管理栏 ── */}
      <div className="px-4 pt-1 pb-3 border-b border-stone-100 shrink-0">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-stone-500 uppercase tracking-wider">
            大纲偏离监控
          </span>
          {hasOutline && (
            <button
              onClick={handleOpenImport}
              className="text-[10px] text-amber-600 hover:text-amber-800 font-medium transition"
            >
              编辑大纲
            </button>
          )}
        </div>

        {outlineLoading ? (
          <div className="h-10 flex items-center gap-2 text-xs text-stone-400">
            <Loader2 size={12} className="animate-spin" /> 加载大纲...
          </div>
        ) : !hasOutline ? (
          <button
            onClick={handleOpenImport}
            className="w-full h-10 rounded-xl border-2 border-dashed border-amber-300 bg-amber-50/50 flex items-center justify-center gap-2 text-xs font-medium text-amber-700 hover:bg-amber-50 hover:border-amber-400 transition"
          >
            <Plus size={14} />
            导入大纲
          </button>
        ) : (
          <div className="space-y-2">
            {/* 大纲概览 */}
            <div className="flex items-center gap-2 p-2 rounded-lg bg-stone-50">
              <ListTree size={14} className="text-stone-500 shrink-0" />
              <span className="text-xs text-stone-600 flex-1 truncate">
                {outlineNodes.length} 条要点
              </span>
              <button
                onClick={() => setShowOutlineDetail(!showOutlineDetail)}
                className="text-[10px] text-stone-400 hover:text-stone-700 transition"
              >
                {showOutlineDetail ? '收起' : '展开'}
              </button>
            </div>

            {/* 大纲展开详情 */}
            {showOutlineDetail && (
              <div className="max-h-32 overflow-y-auto rounded-lg border border-stone-200 p-2 space-y-1">
                {outlineNodes.map((node) => (
                  <div key={node.id} className="text-[11px] text-stone-600 flex items-start gap-2 pl-1">
                    <span className="text-amber-500 font-mono text-[10px] mt-0.5 shrink-0">
                      {node.order + 1}.
                    </span>
                    <span>{node.text}</span>
                  </div>
                ))}
              </div>
            )}

            {/* 检测 + 清空 操作行 */}
            <div className="flex gap-2">
              <button
                onClick={handleCheck}
                disabled={checking}
                className="flex-1 h-9 rounded-lg bg-amber-600 text-white flex items-center justify-center gap-1.5 text-xs font-medium hover:bg-amber-700 transition disabled:opacity-60"
              >
                {checking ? (
                  <>
                    <Loader2 size={12} className="animate-spin" />
                    检测中...
                  </>
                ) : (
                  <>
                    <RefreshCw size={12} />
                    检测偏离
                  </>
                )}
              </button>
              {hasHistory && (
                <button
                  onClick={clearHistory}
                  className="h-9 w-9 rounded-lg bg-stone-100 text-stone-400 hover:bg-red-50 hover:text-red-500 transition flex items-center justify-center"
                  title="清空历史"
                >
                  <Trash2 size={12} />
                </button>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ── 偏离图表 ── */}
      <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4">
        {/* 得分环 + 状态 */}
        {latestScore !== null && (
          <ScoreRing
            score={latestScore}
            status={lastResult?.status ?? (history.length > 0 ? history[history.length - 1].status : 'slight_deviation')}
            animating={animatingScore}
          />
        )}

        {/* 检测分析文字 */}
        {lastResult && (
          <div className={`rounded-xl p-3 ${STATUS_BG_COLORS[lastResult.status]}`}>
            <p className="text-xs leading-relaxed text-stone-700">{lastResult.summary}</p>
            {lastResult.suggestion && (
              <p className="mt-2 text-[11px] leading-relaxed text-stone-500 flex items-start gap-1">
                <Info size={12} className="mt-0.5 shrink-0" />
                {lastResult.suggestion}
              </p>
            )}
          </div>
        )}

        {/* 受影响的大纲要点 */}
        {lastResult?.affected_outline_points && lastResult.affected_outline_points.length > 0 && (
          <div className="rounded-xl border border-red-200 bg-red-50/50 p-3">
            <div className="flex items-center gap-1.5 mb-2">
              <AlertTriangle size={13} className="text-red-500" />
              <span className="text-[11px] font-semibold text-red-700">偏离的大纲要点</span>
            </div>
            <ul className="space-y-1">
              {lastResult.affected_outline_points.map((point, i) => (
                <li key={i} className="text-[11px] text-red-600 flex items-start gap-1.5">
                  <ArrowRight size={10} className="mt-0.5 shrink-0" />
                  {point}
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* 偏离历史折线图 */}
        {hasHistory && (
          <DeviationChart history={history} />
        )}

        {/* 无大纲或无历史时的引导 */}
        {!hasOutline && !outlineLoading && (
          <div className="min-h-[180px] flex flex-col items-center justify-center text-center">
            <FileText size={28} className="text-stone-300 mb-3" />
            <p className="text-xs text-stone-500 leading-relaxed">
              点击上方「导入大纲」<br />
              导入或自动生成故事大纲后<br />
              即可开始检测写作偏离程度
            </p>
          </div>
        )}

        {hasOutline && !lastResult && history.length === 0 && (
          <div className="min-h-[120px] flex flex-col items-center justify-center text-center">
            <RefreshCw size={24} className="text-stone-300 mb-3" />
            <p className="text-xs text-stone-500 leading-relaxed">
              点击「检测偏离」按钮<br />
              对比当前章节与大纲的一致性
            </p>
          </div>
        )}
      </div>

      {/* ── 大纲导入弹窗 ── */}
      {showImportDialog && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="bg-white rounded-2xl shadow-xl w-[420px] max-h-[80vh] flex flex-col mx-4">
            {/* header */}
            <div className="flex items-center justify-between px-5 py-4 border-b border-stone-100 shrink-0">
              <h3 className="text-sm font-bold text-stone-900">
                {hasOutline ? '编辑大纲' : '导入大纲'}
              </h3>
              <button
                onClick={() => setShowImportDialog(false)}
                className="w-7 h-7 rounded-full hover:bg-stone-100 flex items-center justify-center transition"
              >
                <X size={14} className="text-stone-400" />
              </button>
            </div>

            {/* body */}
            <div className="flex-1 overflow-y-auto px-5 py-4 space-y-3">
              <p className="text-xs text-stone-500">
                每行一条大纲要点，按故事推进顺序排列。也可以让 AI 根据你的故事设定自动生成。
              </p>
              <textarea
                value={editingText}
                onChange={(e) => setEditingText(e.target.value)}
                placeholder={`例：\n主角在雨夜觉醒异能\n意外发现身世秘密\n第一次对抗反派势力\n结识关键盟友\n揭开阴谋的第一层面纱...${
                  hasOutline ? '' : '\n\n（每行一条要点，留空可点击「AI 生成」）'
                }`}
                className="w-full h-48 rounded-xl border border-stone-200 px-3 py-3 text-xs leading-relaxed resize-none focus:outline-none focus:ring-2 focus:ring-amber-300 focus:border-transparent"
              />
            </div>

            {/* footer */}
            <div className="px-5 py-4 border-t border-stone-100 shrink-0 space-y-2">
              <button
                onClick={handleSaveOutline}
                disabled={!editingText.trim()}
                className="w-full h-10 rounded-xl bg-amber-600 text-white text-xs font-semibold hover:bg-amber-700 transition disabled:opacity-40 flex items-center justify-center gap-1.5"
              >
                <CheckCircle2 size={14} />
                {hasOutline ? '更新大纲' : '保存大纲'}
              </button>
              <div className="flex gap-2">
                <button
                  onClick={handleAutoGenerate}
                  disabled={generating}
                  className="flex-1 h-9 rounded-lg border border-stone-200 text-xs text-stone-600 hover:bg-stone-50 transition flex items-center justify-center gap-1.5 disabled:opacity-50"
                >
                  {generating ? (
                    <>
                      <Loader2 size={13} className="animate-spin" />
                      AI 生成中...
                    </>
                  ) : (
                    <>
                      <Wand2 size={13} />
                      AI 生成
                    </>
                  )}
                </button>
                {hasOutline && (
                  <button
                    onClick={handleDeleteOutline}
                    className="flex-1 h-9 rounded-lg border border-red-200 text-xs text-red-500 hover:bg-red-50 transition flex items-center justify-center gap-1.5"
                  >
                    <Trash2 size={13} />
                    清空大纲
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** 得分环形图 */
function ScoreRing({
  score,
  status,
  animating,
}: {
  score: number;
  status: DeviationResult['status'];
  animating: boolean;
}) {
  const colorMap: Record<string, string> = {
    on_track: '#10b981',
    slight_deviation: '#f59e0b',
    major_deviation: '#ef4444',
  };
  const color = colorMap[status] || '#6b7280';
  const radius = 32;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (score / 100) * circumference;

  return (
    <div className="flex items-center gap-4 py-2">
      <div className="relative shrink-0">
        <svg width={80} height={80} className={`-rotate-90 ${animating ? 'animate-pulse' : ''}`}>
          <circle cx={40} cy={40} r={radius} fill="none" stroke="#e5e7eb" strokeWidth={6} />
          <circle
            cx={40}
            cy={40}
            r={radius}
            fill="none"
            stroke={color}
            strokeWidth={6}
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={offset}
            style={{ transition: 'stroke-dashoffset 0.8s ease' }}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-lg font-bold text-stone-900" style={{ color }}>
            {score}
          </span>
          <span className="text-[9px] text-stone-400">/100</span>
        </div>
      </div>
      <div className="flex-1 min-w-0">
        <div className={`text-sm font-bold ${STATUS_TEXT_COLORS[status]}`}>
          {STATUS_LABELS[status]}
        </div>
        <div className="mt-1 flex items-center gap-1.5">
          <div className={`w-2 h-2 rounded-full ${STATUS_COLORS[status]}`} />
          <span className="text-[10px] text-stone-400">
            {status === 'on_track' && '内容与大纲紧密贴合'}
            {status === 'slight_deviation' && '存在轻微偏离，建议关注'}
            {status === 'major_deviation' && '严重偏离大纲，需立即调整'}
          </span>
        </div>
      </div>
    </div>
  );
}

/** 偏离历史折线图 */
function DeviationChart({ history }: { history: DeviationRecord[] }) {
  const svgRef = useRef<SVGSVGElement>(null);
  const width = 300;
  const height = 140;
  const padding = { top: 10, right: 16, bottom: 24, left: 28 };

  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;

  // Y 轴：0-100
  const yScale = (score: number) =>
    padding.top + plotHeight - (score / 100) * plotHeight;

  // 生成 path data
  const points = history.map((r, i) => {
    const x = padding.left + (i / Math.max(history.length - 1, 1)) * plotWidth;
    const y = yScale(r.score);
    return { x, y, ...r };
  });

  const linePath = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x},${p.y}`).join(' ');

  // 阈值线
  const y80 = yScale(80);
  const y50 = yScale(50);

  // X 轴标签（取几个关键点）
  const xLabels = points.filter((_, i, arr) => {
    if (arr.length <= 5) return true;
    return i % Math.ceil(arr.length / 5) === 0 || i === arr.length - 1;
  });

  const formatTime = (ts: number) => {
    const d = new Date(ts);
    return `${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}`;
  };

  return (
    <div className="rounded-xl border border-stone-200 overflow-hidden">
      <div className="px-4 py-2 border-b border-stone-100 flex items-center justify-between">
        <span className="text-[10px] font-semibold text-stone-500 uppercase tracking-wider">
          偏离趋势
        </span>
        <span className="text-[9px] text-stone-400">
          最近 {history.length} 次检测
        </span>
      </div>
      <div className="px-3 py-2">
        <svg ref={svgRef} viewBox={`0 0 ${width} ${height}`} className="w-full h-auto">
          {/* 背景色带 */}
          {/* 绿区 80-100 */}
          <rect x={padding.left} y={padding.top} width={plotWidth} height={y80 - padding.top} fill="#ecfdf5" />
          {/* 黄区 50-80 */}
          <rect x={padding.left} y={y80} width={plotWidth} height={y50 - y80} fill="#fffbeb" />
          {/* 红区 0-50 */}
          <rect x={padding.left} y={y50} width={plotWidth} height={padding.top + plotHeight - y50} fill="#fef2f2" />

          {/* 阈值线 */}
          <line x1={padding.left} y1={y80} x2={width - padding.right} y2={y80} stroke="#f59e0b" strokeWidth={0.8} strokeDasharray="4,3" opacity={0.6} />
          <line x1={padding.left} y1={y50} x2={width - padding.right} y2={y50} stroke="#ef4444" strokeWidth={0.8} strokeDasharray="4,3" opacity={0.6} />

          {/* 阈值标签 */}
          <text x={padding.left + 2} y={y80 + 10} fontSize={7} fill="#f59e0b" opacity={0.7}>80</text>
          <text x={padding.left + 2} y={y50 - 3} fontSize={7} fill="#ef4444" opacity={0.7}>50</text>

          {/* 折线 */}
          {points.length > 1 && (
            <path d={linePath} fill="none" stroke="#3b82f6" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" />
          )}

          {/* 数据点 */}
          {points.map((p, i) => (
            <circle
              key={i}
              cx={p.x}
              cy={p.y}
              r={3}
              fill={p.score >= 80 ? '#10b981' : p.score >= 50 ? '#f59e0b' : '#ef4444'}
              stroke="white"
              strokeWidth={1.5}
            />
          ))}

          {/* X 轴标签 */}
          {xLabels.map((p, i) => (
            <text
              key={i}
              x={p.x}
              y={height - 4}
              fontSize={7}
              fill="#9ca3af"
              textAnchor="middle"
            >
              {formatTime(p.timestamp)}
            </text>
          ))}
        </svg>
      </div>

      {/* 图例 */}
      <div className="flex items-center justify-center gap-4 pb-3">
        <span className="flex items-center gap-1 text-[9px] text-stone-500">
          <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 shrink-0" />
          80-100 正常
        </span>
        <span className="flex items-center gap-1 text-[9px] text-stone-500">
          <span className="w-2.5 h-2.5 rounded-full bg-amber-500 shrink-0" />
          50-79 注意
        </span>
        <span className="flex items-center gap-1 text-[9px] text-stone-500">
          <span className="w-2.5 h-2.5 rounded-full bg-red-500 shrink-0" />
          0-49 危险
        </span>
      </div>
    </div>
  );
}
