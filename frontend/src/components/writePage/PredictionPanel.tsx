/**
 * 走向预测面板：分析当前故事状态，推演 2-3 条可能走向。
 *
 * 核心体验：
 * - 一键生成 → 展示世界状态快照 + 走向分支 + 写作建议
 * - 每条走向可展开查看角色决策链和伏笔收束
 * - 预测结果持久化到 localStorage，避免重复调用
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, Compass, ChevronDown, ChevronRight, Users, Zap, BookOpen, Lightbulb, Database } from 'lucide-react';
import { toast } from 'sonner';
import type { PredictionResult, PredictionBranch, GraphCharacter } from '../../lib/api/stories';
import { predictStoryDirection, buildStoryGraph, listGraphCharacters, getTaskStatus, cancelGraphBuild } from '../../lib/api/stories';

interface Props {
  storyId: number;
  onCharactersDiscovered?: (characters: GraphCharacter[]) => void;
  /** 图谱构建完成时回调，通知父组件拉取所有实体填充设定面板 */
  onGraphBuilt?: () => void;
}

const PROBABILITY_COLORS: Record<string, string> = {
  '高': 'bg-emerald-100 text-emerald-700',
  '中': 'bg-amber-100 text-amber-700',
  '低': 'bg-stone-100 text-stone-500',
};

function BranchCard({ branch, index }: { branch: PredictionBranch; index: number }) {
  const [expanded, setExpanded] = useState(index === 0);

  return (
    <div className="rounded-lg border border-stone-200 overflow-hidden">
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="w-full flex items-center gap-2 px-3 py-2.5 text-left hover:bg-stone-50 transition"
      >
        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <Compass size={14} className="text-violet-500 shrink-0" />
        <span className="flex-1 text-sm font-medium text-stone-800 truncate">{branch.title}</span>
        <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded ${PROBABILITY_COLORS[branch.probability] || 'bg-stone-100 text-stone-500'}`}>
          {branch.probability}概率
        </span>
      </button>

      {expanded && (
        <div className="px-3 pb-3 space-y-3">
          {/* 情节发展 */}
          <p className="text-sm text-stone-700 leading-relaxed whitespace-pre-wrap">{branch.storyline}</p>

          {/* 角色决策 */}
          {branch.character_decisions.length > 0 && (
            <div>
              <div className="flex items-center gap-1 text-xs font-medium text-stone-500 mb-1.5">
                <Users size={11} />
                角色决策
              </div>
              <div className="space-y-1">
                {branch.character_decisions.map((d, i) => (
                  <div key={i} className="text-xs text-stone-600 pl-3 border-l-2 border-violet-200">
                    <span className="font-medium text-stone-800">{d.character}</span>
                    ：{d.decision}
                    <span className="text-stone-400">（{d.reason}）</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 高潮/转折 */}
          {branch.climax_point && (
            <div className="flex items-start gap-1.5 text-xs text-stone-600">
              <Zap size={11} className="text-amber-500 shrink-0 mt-0.5" />
              <span>转折点：{branch.climax_point}</span>
            </div>
          )}

          {/* 伏笔收束 */}
          {branch.foreshadowing_resolution.length > 0 && (
            <div>
              <div className="flex items-center gap-1 text-xs font-medium text-stone-500 mb-1">
                <BookOpen size={11} />
                伏笔收束
              </div>
              {branch.foreshadowing_resolution.map((f, i) => (
                <div key={i} className="text-xs text-stone-600 pl-3">• {f}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function PredictionPanel({ storyId, onCharactersDiscovered, onGraphBuilt }: Props) {
  const [result, setResult] = useState<PredictionResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [buildingGraph, setBuildingGraph] = useState(false);
  const [graphBuildProgress, setGraphBuildProgress] = useState(0);
  const [graphBuildMessage, setGraphBuildMessage] = useState('');
  const [graphBuilt, setGraphBuilt] = useState(false);

  // 从 localStorage 恢复缓存
  useEffect(() => {
    try {
      const cached = localStorage.getItem(`prediction:${storyId}`);
      if (cached) setResult(JSON.parse(cached));
      const graphFlag = localStorage.getItem(`graphBuilt:${storyId}`);
      if (graphFlag === 'true') setGraphBuilt(true);
    } catch { /* 忽略损坏数据 */ }
  }, [storyId]);

  const handleBuildGraph = useCallback(async () => {
    setBuildingGraph(true);
    setGraphBuildProgress(0);
    setGraphBuildMessage('正在启动构建任务…');
    try {
      const data = await buildStoryGraph(storyId) as any;
      const taskId = data.task_id;

      // 轮询任务进度
      const pollInterval = setInterval(async () => {
        try {
          const task = await getTaskStatus(taskId);
          setGraphBuildProgress(task.progress);
          setGraphBuildMessage(task.message || '处理中…');

          if (task.status === 'completed') {
            clearInterval(pollInterval);
            const result = task.result as any;
            const wasCancelled = result?.cancelled;
            setGraphBuilt(!wasCancelled);
            if (!wasCancelled) {
              localStorage.setItem(`graphBuilt:${storyId}`, 'true');
            }

            if (!wasCancelled) {
              try {
                const { characters: discovered } = await listGraphCharacters(storyId);
                if (discovered.length > 0 && onCharactersDiscovered) {
                  onCharactersDiscovered(discovered);
                }
              } catch { /* 角色拉取失败不影响主流程 */ }
              onGraphBuilt?.();
            }

            toast.success(wasCancelled ? '构建已中断' : '知识图谱构建完成', {
              description: wasCancelled
                ? `已保留 ${result?.total_entities || '?'} 个实体、${result?.total_edges || '?'} 个关系`
                : `已提取 ${result?.total_entities || '?'} 个实体、${result?.total_edges || '?'} 个关系`,
            });
            setBuildingGraph(false);
          } else if (task.status === 'failed') {
            clearInterval(pollInterval);
            toast.error('图谱构建失败', { description: task.error || '未知错误' });
            setBuildingGraph(false);
          }
        } catch {
          clearInterval(pollInterval);
          setBuildingGraph(false);
        }
      }, 2000);
    } catch (err) {
      toast.error('图谱构建失败', { description: err instanceof Error ? err.message : '请确认 Neo4j 已启动' });
      setBuildingGraph(false);
    }
  }, [storyId, onCharactersDiscovered, onGraphBuilt]);

  const handlePredict = useCallback(async () => {
    setLoading(true);
    try {
      const data = await predictStoryDirection(storyId);
      setResult(data);
      localStorage.setItem(`prediction:${storyId}`, JSON.stringify(data));
    } catch (err) {
      toast.error('预测失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  return (
    <div className="flex flex-col h-full">
      {/* 图谱 + 预测 按钮 */}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={handleBuildGraph}
          disabled={buildingGraph}
          className={`flex items-center justify-center gap-1.5 flex-1 px-3 py-2.5 rounded-lg text-sm font-medium transition ${
            graphBuilt
              ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
              : 'bg-stone-100 text-stone-700 hover:bg-stone-200'
          } disabled:opacity-50 disabled:cursor-not-allowed`}
          title={graphBuilt ? '图谱已构建，点击可更新' : '构建知识图谱（需 Neo4j）'}
        >
          {buildingGraph ? <Loader2 size={14} className="animate-spin" /> : <Database size={14} />}
          {buildingGraph
            ? <span className="truncate text-xs">{graphBuildMessage}</span>
            : graphBuilt ? '更新图谱' : '构建图谱'}
        </button>
        {buildingGraph && (
          <button
            type="button"
            onClick={async () => {
              await cancelGraphBuild(storyId);
              setBuildingGraph(false);
              toast.info('已发送中断信号');
            }}
            className="px-2 py-2.5 rounded-lg text-sm font-medium bg-red-50 text-red-600 hover:bg-red-100 transition"
            title="中断构建"
          >
            停止
          </button>
        )}
        <button
          type="button"
          onClick={handlePredict}
          disabled={loading}
          className="flex items-center justify-center gap-1.5 flex-1 px-3 py-2.5 rounded-lg bg-violet-500 text-white text-sm font-medium hover:bg-violet-600 disabled:bg-stone-300 disabled:cursor-not-allowed transition"
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <Compass size={14} />}
          {loading ? '推演中...' : '预测走向'}
        </button>
      </div>

      {/* 构建进度条 */}
      {buildingGraph && (
        <div className="mt-2 px-1">
          <div className="w-full bg-stone-100 rounded-full h-1.5 overflow-hidden">
            <div
              className="bg-violet-400 h-full rounded-full transition-all duration-500"
              style={{ width: `${graphBuildProgress}%` }}
            />
          </div>
        </div>
      )}

      {/* 结果区 */}
      {result && (
        <div className="flex-1 overflow-y-auto mt-3 space-y-4">
          {/* 综合分析 */}
          {result.analysis_summary && (
            <div className="rounded-lg bg-violet-50 px-3 py-2.5">
              <p className="text-sm text-violet-900 leading-relaxed">{result.analysis_summary}</p>
            </div>
          )}

          {/* 世界状态摘要 */}
          <div className="space-y-2">
            {result.world_snapshot.tone_and_pacing && (
              <div className="text-xs text-stone-500">
                叙事节奏：<span className="text-stone-700 font-medium">{result.world_snapshot.tone_and_pacing}</span>
              </div>
            )}
            {result.world_snapshot.conflicts.length > 0 && (
              <div>
                <div className="text-xs font-medium text-stone-500 mb-1">活跃冲突</div>
                {result.world_snapshot.conflicts.map((c, i) => (
                  <div key={i} className="text-xs text-stone-600 pl-2 border-l-2 border-amber-300">• {c}</div>
                ))}
              </div>
            )}
          </div>

          {/* 走向分支 */}
          <div className="space-y-2">
            <div className="text-xs font-medium text-stone-500">推演走向</div>
            {result.branches.map((branch, i) => (
              <BranchCard key={i} branch={branch} index={i} />
            ))}
          </div>

          {/* 写作建议 */}
          {result.writing_suggestions.length > 0 && (
            <div>
              <div className="flex items-center gap-1 text-xs font-medium text-stone-500 mb-1.5">
                <Lightbulb size={11} className="text-amber-500" />
                写作建议
              </div>
              {result.writing_suggestions.map((s, i) => (
                <div key={i} className="text-xs text-stone-600 pl-3 border-l-2 border-emerald-300 mb-1">{s}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 按钮区提示 */}
      {!graphBuilt && !buildingGraph && (
        <p className="text-[11px] text-amber-600 text-center mt-1.5">
          提示：预测走向需要先构建知识图谱，请点击"构建图谱"
        </p>
      )}

      {/* 空状态 */}
      {!result && !loading && (
        <div className="flex-1 flex flex-col items-center justify-center text-stone-400 py-8">
          <Compass size={32} strokeWidth={1.2} />
          {graphBuilt ? (
            <>
              <p className="mt-2 text-sm">点击上方按钮，AI 将分析当前故事</p>
              <p className="text-xs mt-1">推演 2-3 条可能的走向</p>
            </>
          ) : (
            <>
              <p className="mt-2 text-sm">请先构建知识图谱</p>
              <p className="text-xs mt-1">构建完成后即可预测走向</p>
            </>
          )}
        </div>
      )}
    </div>
  );
}
