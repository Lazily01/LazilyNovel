/**
 * 角色推演面板：让角色自主决策，碰撞产生情节。
 *
 * 用户输入推演情境 → LLM 模拟每个角色2-3轮决策 → 展示碰撞结果
 */
import { useState } from 'react';
import { Loader2, Drama, ChevronDown, ChevronRight } from 'lucide-react';
import { toast } from 'sonner';
import type { SimulationResult, SimulationRound } from '../../lib/api/stories';
import { simulateCharacters } from '../../lib/api/stories';

interface Props {
  storyId: number;
  chapterContent?: string;
}

function RoundCard({ round }: { round: SimulationRound }) {
  const [expanded, setExpanded] = useState(true);

  return (
    <div className="rounded-lg border border-stone-200 overflow-hidden">
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-stone-50 transition"
      >
        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <span className="text-xs font-semibold text-stone-700">第 {round.round_number} 轮</span>
        <span className="flex-1 text-xs text-stone-500 truncate">{round.situation}</span>
      </button>

      {expanded && (
        <div className="px-3 pb-3 space-y-2">
          {round.character_simulations.map((sim, i) => (
            <div key={i} className="rounded-md bg-stone-50 p-2.5 space-y-1">
              <div className="flex items-center gap-1.5">
                <span className="text-xs font-semibold text-violet-700">{sim.character_name}</span>
                <span className="text-[10px] text-stone-400">{sim.emotional_state}</span>
              </div>
              <div className="text-xs text-stone-700">
                <span className="font-medium">决策：</span>{sim.decision}
              </div>
              <div className="text-xs text-stone-500 pl-2 border-l-2 border-stone-300">
                {sim.reasoning}
              </div>
              {sim.dialogue_preview && (
                <div className="text-xs text-stone-600 italic pl-2">「{sim.dialogue_preview}」</div>
              )}
            </div>
          ))}
          {round.outcome && (
            <div className="text-xs text-stone-600 bg-amber-50 rounded-md px-2.5 py-2">
              结果：{round.outcome}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function SimulationPanel({ storyId, chapterContent: _chapterContent }: Props) {
  const [scenario, setScenario] = useState('');
  const [result, setResult] = useState<SimulationResult | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSimulate = async () => {
    if (!scenario.trim()) {
      toast.error('请输入推演情境');
      return;
    }
    setLoading(true);
    try {
      const data = await simulateCharacters(storyId, scenario.trim());
      setResult(data);
    } catch (err) {
      toast.error('推演失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex flex-col h-full">
      {/* 情境输入 */}
      <textarea
        value={scenario}
        onChange={(e) => setScenario(e.target.value)}
        placeholder="描述一个推演情境，如：主角发现反派的真实身份..."
        className="w-full h-24 rounded-lg border border-stone-200 px-3 py-2.5 text-sm text-stone-800 placeholder:text-stone-400 resize-none focus:outline-none focus:ring-2 focus:ring-violet-300"
      />
      <button
        type="button"
        onClick={handleSimulate}
        disabled={loading || !scenario.trim()}
        className="flex items-center justify-center gap-2 w-full mt-2 px-3 py-2.5 rounded-lg bg-violet-500 text-white text-sm font-medium hover:bg-violet-600 disabled:bg-stone-300 disabled:cursor-not-allowed transition"
      >
        {loading ? <Loader2 size={14} className="animate-spin" /> : <Drama size={14} />}
        {loading ? '角色推演中...' : '开始推演'}
      </button>

      {/* 结果 */}
      {result && (
        <div className="flex-1 overflow-y-auto mt-3 space-y-3">
          {result.rounds.map((round) => (
            <RoundCard key={round.round_number} round={round} />
          ))}
          {result.climax && (
            <div className="rounded-lg bg-amber-50 px-3 py-2.5">
              <div className="text-xs font-medium text-amber-800">高潮/转折</div>
              <div className="text-sm text-amber-900">{result.climax}</div>
            </div>
          )}
          {result.unresolved_tensions.length > 0 && (
            <div>
              <div className="text-xs font-medium text-stone-500 mb-1">未解决张力</div>
              {result.unresolved_tensions.map((t, i) => (
                <div key={i} className="text-xs text-stone-600 pl-2 border-l-2 border-rose-300">• {t}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {!result && !loading && (
        <div className="flex-1 flex flex-col items-center justify-center text-stone-400 py-8">
          <Drama size={32} strokeWidth={1.2} />
          <p className="mt-2 text-sm">输入情境后，AI 将模拟角色决策</p>
          <p className="text-xs mt-1">角色会基于性格和动机自主行动</p>
        </div>
      )}
    </div>
  );
}
