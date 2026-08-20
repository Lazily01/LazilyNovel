import { useEffect, useRef, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { toast } from 'sonner';
import {
  createScript,
  streamScriptOutline,
  type QualityGate,
} from '../lib/api/scriptWriting';
import type { Story } from '../api';

const GENRES = ['男频逆袭', '女频打脸', '家庭伦理', '悬疑', '都市', '古装', '科幻'];

const LENGTH_PRESETS = [
  { label: '30集 × 3分钟', episodes: 30, minutes: 3 },
  { label: '60集 × 2分钟', episodes: 60, minutes: 2 },
  { label: '12集 × 5分钟', episodes: 12, minutes: 5 },
];

interface Props {
  open: boolean;
  onClose: () => void;
  onCreated: (story: Story) => void;
}

/** 新建剧本：秒建作品 → 流式生成骨架五件套（实时进度）→ 完成后进入写作页。 */
export default function NewScriptDialog({ open, onClose, onCreated }: Props) {
  const [prompt, setPrompt] = useState('');
  const [genre, setGenre] = useState('');
  const [lengthIdx, setLengthIdx] = useState(0);
  const [title, setTitle] = useState('');
  const [phase, setPhase] = useState<'form' | 'generating'>('form');
  const [stageText, setStageText] = useState('');
  const [charCount, setCharCount] = useState(0);
  const [gates, setGates] = useState<QualityGate[]>([]);
  const [story, setStory] = useState<Story | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (open) {
      setPrompt('');
      setGenre('');
      setLengthIdx(0);
      setTitle('');
      setPhase('form');
      setStageText('');
      setCharCount(0);
      setGates([]);
      setStory(null);
    }
    return () => abortRef.current?.abort();
  }, [open]);

  if (!open) return null;

  const preset = LENGTH_PRESETS[lengthIdx];

  const runOutlineStream = async (target: Story) => {
    setPhase('generating');
    setStageText('正在生成骨架五件套（人物表 / 场景表 / 爽点表 / 分集梗概）…');
    setCharCount(0);
    setGates([]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      for await (const ev of streamScriptOutline(target.id, ctrl.signal)) {
        if (ev.event === 'stage' && typeof ev.data === 'object' && ev.data) {
          setStageText(String((ev.data as { text?: string }).text ?? ''));
        } else if (ev.event === 'delta') {
          const chunk = String(ev.data ?? '');
          setCharCount((n) => n + chunk.length);
        } else if (ev.event === 'gates') {
          setGates((ev.data as QualityGate[]) ?? []);
        } else if (ev.event === 'outline') {
          const outline = ev.data as { source?: string };
          const finalStory: Story = { ...target, title: outline.source || target.title };
          toast.success(`《${finalStory.title}》骨架五件套完成，质量门通过`);
          setPhase('form');
          onCreated(finalStory);
          onClose();
          return;
        } else if (ev.event === 'error') {
          toast.error('骨架生成失败', { description: String(ev.data) });
          setPhase('form');
          return;
        }
      }
    } catch {
      if (!ctrl.signal.aborted) {
        toast.error('骨架生成中断，请重试');
        setPhase('form');
      }
    }
  };

  const submit = async () => {
    if (!prompt.trim()) {
      toast.warning('先写一句点子，比如：重生回1998县城当首富');
      return;
    }
    if (phase === 'generating') return;
    try {
      // 已有作品（上次生成失败重试）就直接重新流式生成
      if (story) {
        void runOutlineStream(story);
        return;
      }
      toast.info('正在创建剧本作品…');
      const result = await createScript({
        title: title.trim() || undefined,
        prompt: prompt.trim(),
        genre: genre || undefined,
        episodes: preset.episodes,
        minutes_per_episode: preset.minutes,
      });
      setStory(result.story);
      void runOutlineStream(result.story);
    } catch (err: unknown) {
      toast.error('创建失败', {
        description: err instanceof Error ? err.message : '请稍后重试',
      });
    }
  };

  const cancel = () => {
    if (phase === 'generating') {
      abortRef.current?.abort();
      toast.info('已中止生成，可重新点击开始');
      setPhase('form');
    } else {
      onClose();
    }
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-stone-900/30 backdrop-blur-sm p-4 animate-fade-in-up"
      onClick={() => phase !== 'generating' && onClose()}
    >
      <div
        className="w-full max-w-xl surface overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-4 soft-divider flex items-center justify-between shrink-0">
          <div className="flex items-center gap-2.5">
            <h3 className="text-sm font-bold text-stone-900">新建剧本</h3>
            <span className="text-xs text-stone-400">
              {phase === 'generating' ? '骨架生成中' : '一句话点子 → 骨架五件套 → 逐集写剧本'}
            </span>
          </div>
          <button onClick={cancel} className="p-1 rounded text-stone-400 hover:text-stone-700 hover:bg-stone-100">
            <X size={16} />
          </button>
        </div>

        {phase === 'form' ? (
          <>
            <div className="flex-1 overflow-y-auto p-6 space-y-5">
              <div>
                <label className="block text-xs font-semibold text-stone-600 mb-2">一句话点子</label>
                <textarea
                  autoFocus
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  maxLength={300}
                  placeholder="例：重生回到1998县城，靠记忆当首富，专治各种不服…"
                  className="min-h-[96px] w-full resize-none rounded-xl border border-stone-200 bg-white px-4 py-3 text-sm leading-relaxed text-stone-800 outline-none transition placeholder:text-stone-300 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-stone-600 mb-2">题材（决定爽点类型）</label>
                <div className="flex flex-wrap gap-1.5">
                  {GENRES.map((g) => (
                    <span
                      key={g}
                      onClick={() => setGenre(genre === g ? '' : g)}
                      className={`cursor-pointer rounded-full border px-3 py-1 text-xs transition ${
                        genre === g
                          ? 'border-emerald-400 bg-emerald-50 font-semibold text-emerald-700'
                          : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300 hover:text-emerald-600'
                      }`}
                    >
                      {g}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-stone-600 mb-2">集数 × 单集时长</label>
                <div className="flex flex-wrap gap-2">
                  {LENGTH_PRESETS.map((p, i) => (
                    <span
                      key={p.label}
                      onClick={() => setLengthIdx(i)}
                      className={`cursor-pointer rounded-lg border px-3.5 py-1.5 text-xs transition ${
                        lengthIdx === i
                          ? 'border-emerald-400 bg-emerald-50 font-semibold text-emerald-700'
                          : 'border-stone-200 bg-white text-stone-500 hover:border-emerald-300'
                      }`}
                    >
                      {p.label}
                    </span>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-stone-600 mb-2">
                  剧名<span className="text-stone-400 font-normal">（留空则 AI 起名）</span>
                </label>
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="例：重生之县城首富"
                  className="w-full rounded-xl border border-stone-200 bg-white px-4 py-2.5 text-sm text-stone-800 outline-none transition placeholder:text-stone-300 focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
                />
              </div>
            </div>

            <div className="px-5 py-3 soft-divider bg-stone-50 flex items-center justify-between gap-2 shrink-0">
              <span className="text-[11px] text-stone-400">
                创建作品秒完成；骨架生成时能看到实时进度
              </span>
              <div className="flex items-center gap-2">
                <button onClick={onClose} className="ghost-button px-4 py-2 text-sm">取消</button>
                <button
                  onClick={submit}
                  className="brand-button px-5 py-2 text-sm"
                >
                  {story ? '重新生成骨架' : '开始写剧本'}
                </button>
              </div>
            </div>
          </>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto p-8 flex flex-col items-center justify-center gap-4">
              <Loader2 size={28} className="animate-spin text-emerald-600" />
              <p className="text-sm text-stone-700 text-center max-w-sm">{stageText}</p>
              <p className="text-xs text-stone-400">
                已生成 {charCount.toLocaleString()} 字
                {gates.length > 0 && (
                  <span className="ml-2 text-emerald-600">
                    质量门 {gates.filter((g) => g.ok).length}/{gates.length} 通过
                  </span>
                )}
              </p>
              <p className="text-[11px] text-stone-400">
                LLM 写五件套通常需要 1–3 分钟，请稍候
              </p>
            </div>
            <div className="px-5 py-3 soft-divider bg-stone-50 flex justify-center shrink-0">
              <button onClick={cancel} className="ghost-button px-4 py-2 text-sm">
                中止生成
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
