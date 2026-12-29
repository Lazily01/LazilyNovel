/**
 * 短剧骨架五件套查看 / 微调弹窗。
 *
 * 数据源是服务端 GET /api/scripts/{storyId}/outline（script_outlines 表），
 * 不依赖 localStorage：即使生成中途取消、换浏览器或清了缓存，写作页顶栏「大纲」
 * 都能随时重新打开该书的五件套预览，并直接发起「重新生成骨架」微调。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, RotateCw } from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { getScriptOutline, streamScriptOutline, type QualityGate } from '../../lib/api/scriptWriting';
import type { WizardScriptOutline } from '../homePage/GenWizardModal';
import '../home/v2/home-v2.css';
import '../homePage/genWizard/gen-wizard.css';

const TIER_LABELS: Record<string, string> = {
  lead: '主角',
  support: '重要配角',
  functional: '功能角色',
};

interface Props {
  storyId: number;
  storyTitle?: string;
  onClose: () => void;
}

export default function ScriptOutlineModal({ storyId, storyTitle, onClose }: Props) {
  const [outline, setOutline] = useState<WizardScriptOutline | null>(null);
  const [gates, setGates] = useState<QualityGate[]>([]);
  const [pending, setPending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [generating, setGenerating] = useState(false);
  const [chars, setChars] = useState(0);
  const [adjust, setAdjust] = useState('');
  const [expandedEp, setExpandedEp] = useState<Set<number>>(new Set([0]));
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await getScriptOutline(storyId);
      setGates(res.gates ?? []);
      setPending(Boolean(res.pending));
      if (!res.pending && res.outline && typeof res.outline === 'object') {
        setOutline(res.outline as unknown as WizardScriptOutline);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取短剧骨架失败');
    } finally {
      setLoading(false);
    }
  }, [storyId]);

  useEffect(() => {
    void load();
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [load]);

  const runAdjust = async () => {
    if (generating) return;
    const feedback = adjust.trim();
    if (!feedback) {
      toast.info('请先填写微调意见，例如「把婆婆的名字改成周桂兰」');
      return;
    }
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setGenerating(true);
    setChars(0);
    try {
      for await (const ev of streamScriptOutline(storyId, ctrl.signal, feedback)) {
        if (ev.event === 'error') throw new Error(String(ev.data || '骨架微调失败'));
        if (ev.event === 'delta' && ev.data) setChars((n) => n + String(ev.data).length);
      }
      if (ctrl.signal.aborted) return;
      for (let i = 0; i < 40; i++) {
        const so = await getScriptOutline(storyId);
        if (so.failed) throw new Error(so.error || '骨架微调失败');
        if (!so.pending) {
          setOutline(so.outline as unknown as WizardScriptOutline);
          setGates(so.gates ?? []);
          setPending(false);
          setAdjust('');
          toast.success('短剧骨架已按意见更新');
          return;
        }
        await new Promise((r) => setTimeout(r, 2000));
      }
      toast.info('骨架仍在后台生成，稍后重新打开本弹窗即可查看结果');
    } catch (err) {
      if (!ctrl.signal.aborted) toast.error('短剧骨架微调失败', { description: err instanceof Error ? err.message : '请重试' });
    } finally {
      if (!ctrl.signal.aborted) setGenerating(false);
      if (abortRef.current === ctrl) abortRef.current = null;
    }
  };

  const cancelGenerate = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setGenerating(false);
  };

  return (
    <AppModal
      title={`短剧骨架五件套${storyTitle ? ` · ${storyTitle}` : ''}`}
      description="从服务端作品档案实时读取，可随时查看或微调，不依赖浏览器缓存。"
      size="5xl"
      onClose={onClose}
      escapeDisabled={generating}
      className="popup-wizard script-outline-modal"
    >
      <div className="max-h-[72vh] overflow-y-auto px-7 py-5">
        {loading ? (
          <p className="flex items-center gap-2 py-10 justify-center text-sm text-[var(--c-text-mute)]">
            <Loader2 size={16} className="animate-spin" />正在读取短剧骨架…
          </p>
        ) : error ? (
          <div className="py-8 text-center text-sm text-red-700">
            <p>{error}</p>
            <button type="button" className="hv2-ghost mt-4" onClick={() => void load()}>重试</button>
          </div>
        ) : pending || !outline ? (
          <p className="py-10 text-center text-sm text-[var(--c-text-mute)]">
            短剧骨架尚未生成完成。若刚才中断了生成，可在首页新建短剧处继续或重新生成。
          </p>
        ) : (
          <div className="hwz-cols hwz-script" aria-busy={generating}>
            <div className="hwz-col">
              <h3 className="hwz-title">{outline.source || storyTitle || '未命名短剧'}</h3>
              <p className="hwz-note">
                {String(outline.params?.episodes ?? '')}集 × {String(outline.params?.minutesPerEpisode ?? '')}分钟
                {outline.params?.genre ? ` · ${String(outline.params.genre)}` : ''}
              </p>
              {gates.length > 0 && (
                <p className="hwz-note text-emerald-700">
                  质量门 {gates.filter((g) => g.ok).length}/{gates.length} 通过
                  {gates.filter((g) => !g.ok).map((g) => (
                    <span key={g.name} className="text-amber-700"> · {g.name}</span>
                  ))}
                </p>
              )}
              {outline.adaptation?.core && (
                <div className="hwz-premise">
                  <div className="pl">剧眼</div>
                  <p>{outline.adaptation.core}</p>
                </div>
              )}
              <div className="mt-3 hwz-sec">人物表</div>
              <div className="hwz-cards">
                {(outline.characters ?? []).map((c, i) => (
                  <div key={c.id || i} className="hwz-card">
                    <div className="cl">
                      {c.name}
                      {c.tier && <span className="hwz-note"> · {TIER_LABELS[c.tier] || c.tier}</span>}
                    </div>
                    {c.role && <p>{c.role}</p>}
                    {c.arc && <p className="hwz-note">弧：{c.arc}</p>}
                  </div>
                ))}
              </div>
              <div className="mt-3 hwz-sec">场景表</div>
              <div className="hwz-cards">
                {(outline.scenes ?? []).map((s, i) => (
                  <div key={s.id || i} className="hwz-card">
                    <div className="cl">{s.name}{s.primary ? '（主场景）' : ''}</div>
                  </div>
                ))}
              </div>
              <div className="mt-3 hwz-sec">爽点表</div>
              <div className="hwz-cards">
                {(outline.beats ?? []).map((b, i) => (
                  <div key={b.id || i} className="hwz-card">
                    <div className="cl">第{b.episode}集 [{b.type}] {b.weight === 'major' ? '大爽点' : '小爽点'}</div>
                    <p>{b.setup} → {b.payoff}</p>
                  </div>
                ))}
              </div>
            </div>

            <div className="hwz-col">
              {generating && (
                <div className="mb-3 flex items-center gap-2 text-xs text-[var(--c-text-soft)]">
                  <Loader2 size={13} className="animate-spin" />
                  <span role="status">正在按意见重新生成骨架，已收到 {chars} 字…</span>
                  <button type="button" className="hv2-ghost ml-auto" onClick={cancelGenerate}>取消微调</button>
                </div>
              )}
              <div className="hwz-sec">分集梗概（梗概 / 钩子 / 悬念）</div>
              <div className="hwz-cards">
                {(outline.episodes ?? []).map((e, ei) => {
                  const open = expandedEp.has(ei);
                  return (
                    <div key={e.ep ?? ei} className="hwz-vol">
                      <button
                        type="button"
                        aria-expanded={open}
                        onClick={() => setExpandedEp((prev) => {
                          const next = new Set(prev);
                          if (next.has(ei)) next.delete(ei);
                          else next.add(ei);
                          return next;
                        })}
                      >
                        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                        <span className="vn">第{e.ep}集</span>
                        <span className="vc">{e.hook ? '有钩子' : ''}</span>
                      </button>
                      {open && (
                        <div className="space-y-1 px-3 pb-2 text-xs leading-5 text-stone-600">
                          <p>{e.synopsis}</p>
                          <p className="text-emerald-700">钩子：{e.hook}</p>
                          <p className="text-stone-500">悬念：{e.suspense}</p>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
              <div className="hwz-adjust mt-3">
                <input
                  aria-label="短剧骨架微调意见"
                  value={adjust}
                  onChange={(e) => setAdjust(e.target.value)}
                  placeholder="想调整的地方，如：把婆婆名字改成周桂兰"
                  className="hwz-input"
                  disabled={generating}
                />
                <button
                  type="button"
                  className="hv2-cta shrink-0"
                  onClick={() => void runAdjust()}
                  disabled={!adjust.trim() || generating}
                >
                  {generating ? <Loader2 size={13} className="animate-spin" /> : <><RotateCw size={13} /> 重新生成骨架</>}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </AppModal>
  );
}
