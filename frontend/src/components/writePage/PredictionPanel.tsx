/**
 * 走向预测面板：分析当前故事状态，推演 2-3 条可能走向。
 *
 * V4：快速/深度两档模式
 * - 快速模式（默认）：不需要图谱，直接读最近章节文本，一次 LLM 调用
 * - 深度模式：需要图谱，走 ReACT 多轮推理
 *
 * 核心体验：
 * - 一键生成 → 展示走向分支 + 写作建议
 * - 每条走向可展开查看角色决策链和伏笔收束
 * - 预测结果持久化到 localStorage，避免重复调用
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, Compass, ChevronDown, ChevronRight, Users, Zap, BookOpen, Lightbulb, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import type { PredictionResult, PredictionBranch, GraphCharacter } from '../../lib/api/stories';
import { predictStoryDirection, getGraphStatus, listGraphCharacters, type GraphStatus } from '../../lib/api/stories';

interface Props {
  storyId: number;
  onCharactersDiscovered?: (characters: GraphCharacter[]) => void;
  /** 图谱构建完成时回调（保留兼容，但本面板不再触发构建） */
  onGraphBuilt?: () => void;
  /** 跳转到设定 Tab（用于未构建时的引导） */
  onGoToSettings?: () => void;
}

type PredictMode = 'fast' | 'deep';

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

export default function PredictionPanel({ storyId, onCharactersDiscovered, onGoToSettings }: Props) {
  const [result, setResult] = useState<PredictionResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [graphStatus, setGraphStatus] = useState<GraphStatus | null>(null);
  const [checkingGraph, setCheckingGraph] = useState(true);
  const [mode, setMode] = useState<PredictMode>('fast');

  // 从 localStorage 恢复缓存
  useEffect(() => {
    try {
      const cached = localStorage.getItem(`prediction:${storyId}`);
      if (cached) setResult(JSON.parse(cached));
    } catch { /* 忽略损坏数据 */ }
  }, [storyId]);

  // 进入时查图谱状态（轻量）
  const refreshGraphStatus = useCallback(async () => {
    setCheckingGraph(true);
    try {
      const s = await getGraphStatus(storyId);
      setGraphStatus(s);
    } catch {
      setGraphStatus(null);
    } finally {
      setCheckingGraph(false);
    }
  }, [storyId]);

  useEffect(() => {
    refreshGraphStatus();
  }, [refreshGraphStatus]);

  const graphBuilt = Boolean(graphStatus?.built && (graphStatus?.total_entities ?? 0) > 0);

  const handlePredict = useCallback(async () => {
    setLoading(true);
    try {
      const data = await predictStoryDirection(storyId, mode);
      setResult(data);
      localStorage.setItem(`prediction:${storyId}`, JSON.stringify(data));
      // 预测成功后顺便刷新一下角色（兼容旧 onCharactersDiscovered）
      if (mode === 'deep') {
        try {
          const { characters: discovered } = await listGraphCharacters(storyId);
          if (discovered.length > 0 && onCharactersDiscovered) {
            onCharactersDiscovered(discovered);
          }
        } catch { /* 角色拉取失败不影响主流程 */ }
      }
    } catch (err) {
      toast.error('预测失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setLoading(false);
    }
  }, [storyId, mode, onCharactersDiscovered]);

  return (
    <div className="flex flex-col h-full">
      {/* 模式切换 */}
      <div className="flex items-center gap-1 mb-3 p-0.5 bg-stone-100 rounded-lg w-fit">
        <button
          type="button"
          onClick={() => setMode('fast')}
          className={`px-3 py-1.5 rounded-md text-xs font-medium transition ${
            mode === 'fast'
              ? 'bg-white text-violet-700 shadow-sm'
              : 'text-stone-500 hover:text-stone-700'
          }`}
        >
          快速
        </button>
        <button
          type="button"
          onClick={() => setMode('deep')}
          className={`px-3 py-1.5 rounded-md text-xs font-medium transition ${
            mode === 'deep'
              ? 'bg-white text-violet-700 shadow-sm'
              : 'text-stone-500 hover:text-stone-700'
          }`}
        >
          深度
        </button>
      </div>

      {/* 模式说明 */}
      <div className="text-[10px] text-stone-400 mb-3">
        {mode === 'fast'
          ? '快速模式：直接分析最近章节内容，几秒出结果'
          : '深度模式：结合整部作品记忆进行多轮推理'}
      </div>

      {/* 深度模式未构建图谱时的提示 */}
      {mode === 'deep' && !checkingGraph && !graphBuilt && (
        <div className="mb-3 rounded-lg bg-amber-50 border border-amber-200 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs font-medium text-amber-800">
            <ShieldCheck size={12} />
            深度模式需要先同步作品记忆
          </div>
          {onGoToSettings && (
            <button
              onClick={onGoToSettings}
              className="mt-2 text-xs text-emerald-600 hover:text-emerald-700 font-medium"
            >
              去设定同步作品记忆 →
            </button>
          )}
        </div>
      )}

      {/* 预测按钮 */}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={handlePredict}
          disabled={loading || (mode === 'deep' && !graphBuilt)}
          className="flex items-center justify-center gap-1.5 flex-1 px-3 py-2.5 rounded-lg bg-violet-500 text-white text-sm font-medium hover:bg-violet-600 disabled:bg-stone-300 disabled:cursor-not-allowed transition"
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <Compass size={14} />}
          {loading ? '推演中...' : mode === 'fast' ? '快速预测' : '深度预测'}
        </button>
      </div>

      {/* 图谱状态小提示 */}
      {graphBuilt && (
        <div className="mt-2 text-[10px] text-stone-400 text-center">
          作品记忆已同步（{graphStatus?.character_count ?? 0} 角色 / {graphStatus?.foreshadowing_count ?? 0} 伏笔）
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

          {/* 世界状态摘要（仅深度模式有） */}
          {result.world_snapshot && (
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
          )}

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

      {/* 空状态 */}
      {!result && !loading && (
        <div className="flex-1 flex flex-col items-center justify-center text-stone-400 py-8">
          <Compass size={32} strokeWidth={1.2} />
          <p className="mt-2 text-sm">点击上方按钮，AI 将分析当前故事</p>
          <p className="text-xs mt-1">推演 2-3 条可能的走向</p>
        </div>
      )}
    </div>
  );
}
