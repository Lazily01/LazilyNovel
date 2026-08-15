/**
 * 章节体检面板（右侧栏第三 Tab）：确定性机械检查，无需 LLM。
 * 规则移植自 novel-writer 的 check_novel.py：字数 / 感知密度 / AI 味模具句 / 视角一致性等。
 */
import { useCallback, useState } from 'react';
import { toast } from 'sonner';
import { ClipboardCheck, RotateCw, TriangleAlert } from 'lucide-react';
import { runChapterCheckup, type CheckupResponse } from '../../lib/api/market';
import { Spinner } from '../market/loading';

export default function CheckupPanel({ getChapterContent }: { getChapterContent: () => string }) {
  const [target, setTarget] = useState(2500);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<CheckupResponse | null>(null);

  const run = useCallback(async () => {
    const text = getChapterContent();
    if (!text.trim()) {
      toast.error('正文为空', { description: '先写点内容再体检' });
      return;
    }
    setRunning(true);
    setResult(null);
    try {
      const res = await runChapterCheckup({ html: text, target });
      setResult(res);
      if (res.passed) {
        toast.success('体检通过', { description: '机械指标全部达标，仍建议人工通读一遍' });
      } else {
        toast.warning('体检发现 ' + res.failures.length + ' 个问题', { description: '详情见下方清单' });
      }
    } catch (err) {
      toast.error('体检失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setRunning(false);
    }
  }, [getChapterContent, target]);

  const hits = result ? [...result.metrics.template_hits, ...result.metrics.posture_hits] : [];

  return (
    <div className="h-full flex flex-col overflow-hidden">
      {/* 控制区 */}
      <div className="px-3.5 py-3 border-b border-stone-100 shrink-0 flex items-center gap-2">
        <div className="flex items-center gap-1.5 flex-1 min-w-0">
          <span className="text-[11px] text-stone-400 shrink-0">目标字数</span>
          <input
            type="number"
            min={500}
            max={10000}
            value={target}
            onChange={(e) => setTarget(Number(e.target.value) || 2500)}
            className="w-20 h-7 rounded-md border border-stone-200 bg-white px-2 text-xs text-stone-700 focus:outline-none focus:ring-2 focus:ring-emerald-200"
          />
          <span className="text-[10.5px] text-stone-300">±200</span>
        </div>
        <button
          onClick={() => void run()}
          disabled={running}
          className="inline-flex items-center gap-1.5 h-7 px-3 rounded-md bg-emerald-500 text-white text-xs font-semibold hover:bg-emerald-600 disabled:opacity-60 transition"
        >
          {running ? <Spinner size={12} /> : <ClipboardCheck size={13} />}
          {running ? '体检中…' : '体检'}
        </button>
      </div>

      {/* 结果区 */}
      <div className="flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3">
        {!result && !running && (
          <div className="py-10 text-center">
            <p className="text-[12px] text-stone-400 leading-6">
              一键检查当前章节的机械指标：
              <br />
              字数、感知密度、身体感官、AI 味模具句、视角一致性、节奏。
            </p>
          </div>
        )}

        {running && (
          <div className="flex flex-col items-center py-12 gap-4 animate-fade-in">
            <div className="relative w-10 h-10">
              <div className="absolute inset-0 rounded-full border-2 border-emerald-100" />
              <div className="absolute inset-0 rounded-full border-2 border-emerald-500 border-t-transparent animate-spin" />
              <ClipboardCheck size={16} className="absolute inset-0 m-auto text-emerald-600" />
            </div>
            <p className="text-[12px] text-stone-400 animate-pulse">正在扫描章节文本…</p>
          </div>
        )}

        {!running && result && (
          <div className="animate-fade-in space-y-3">
            {/* 结论横幅 */}
            <div
              className={`flex items-center gap-2 rounded-lg px-3 py-2.5 text-[12px] font-semibold ${
                result.passed ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
              }`}
            >
              {result.passed ? <ClipboardCheck size={14} /> : <TriangleAlert size={14} />}
              {result.passed
                ? `机械指标通过 · ${result.metrics.word_count} 字`
                : `${result.failures.length} 项未达标 · ${result.metrics.word_count} 字`}
              {result.metrics.hero_perception != null && (
                <span className="ml-auto text-[10.5px] font-normal text-stone-400">
                  主角附近感知 {result.metrics.hero_perception} 处
                </span>
              )}
            </div>

            {/* 规则清单（折叠展示未通过的） */}
            <div className="rounded-lg border border-stone-100 overflow-hidden">
              <div className="px-3 py-2 bg-stone-50 text-[11px] font-semibold text-stone-400">
                指标明细
              </div>
              <div className="divide-y divide-stone-50 max-h-44 overflow-y-auto">
                {result.rules.map((r) => (
                  <div key={r.label} className="flex items-center justify-between px-3 py-1.5 text-[11.5px]">
                    <span className={r.passed ? 'text-stone-500' : 'text-amber-700 font-medium'}>
                      {r.label}
                    </span>
                    <span className={`tabular-nums ${r.passed ? 'text-stone-400' : 'text-amber-700 font-semibold'}`}>
                      {r.value} <span className="text-stone-300">/ {r.limit}</span>
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* AI 味命中片段 */}
            {hits.length > 0 && (
              <div>
                <div className="text-[11px] font-semibold text-amber-600 mb-1.5">
                  模板句命中（{hits.length}）
                </div>
                <div className="space-y-1.5">
                  {hits.map((h, i) => (
                    <div key={i} className="rounded-md bg-amber-50 px-2.5 py-1.5 text-[11.5px] text-stone-600 leading-5">
                      「{h.snippet}」
                    </div>
                  ))}
                </div>
              </div>
            )}

            {result.failures.length > 0 && (
              <div>
                <div className="text-[11px] font-semibold text-stone-400 mb-1.5">未达标项</div>
                <ul className="space-y-1">
                  {result.failures.map((f) => (
                    <li key={f} className="text-[11.5px] text-stone-500 flex gap-1.5 leading-5">
                      <span className="text-amber-500 shrink-0 mt-0.5">•</span>
                      {f}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <button
              onClick={() => void run()}
              className="w-full inline-flex items-center justify-center gap-1.5 h-8 rounded-md border border-stone-200 text-xs text-stone-500 hover:border-emerald-300 hover:text-emerald-700 transition"
            >
              <RotateCw size={12} /> 重新体检
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
