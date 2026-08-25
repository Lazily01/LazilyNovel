/**
 * 短剧改编（实验室）：一句话改编要求 → 秒建剧本作品 → 流式生成骨架五件套。
 *
 * 后端（scriptWriting.ts + script_writer.py）：
 * - createScript        秒建剧本作品（length_type=script）
 * - streamScriptOutline 流式骨架：stage → delta → outline → gates → done
 * 骨架落盘后，进入写作页可由 AI 对话逐集写剧本正文。
 */
import { useRef, useState } from 'react';
import { ArrowRight, Clapperboard, Loader2, ShieldCheck, ShieldX, Square } from 'lucide-react';
import { toast } from 'sonner';
import { createScript, streamScriptOutline, type QualityGate } from '../../lib/api/scriptWriting';

interface Props {
  onBack: () => void;
  /** 骨架落盘后进入写作页写第 1 集 */
  onOpenScript: (storyId: number) => void;
}

export default function ScriptStudio({ onBack, onOpenScript }: Props) {
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');
  const [episodes, setEpisodes] = useState(30);

  const [storyId, setStoryId] = useState<number | null>(null);
  const [generating, setGenerating] = useState(false);
  const [stage, setStage] = useState('');
  const [outline, setOutline] = useState<Record<string, unknown> | null>(null);
  const [gates, setGates] = useState<QualityGate[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const handleGenerate = async () => {
    if (!prompt.trim()) {
      toast.error('先写一句改编要求');
      return;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    setGenerating(true);
    setError(null);
    setOutline(null);
    setGates(null);
    setStage('正在创建剧本作品…');
    try {
      const created = await createScript({
        title: title.trim() || undefined,
        prompt: prompt.trim(),
        episodes,
        minutes_per_episode: 3,
      });
      setStoryId(created.story.id);
      for await (const ev of streamScriptOutline(created.story.id, controller.signal)) {
        if (ev.event === 'stage') {
          const d = ev.data as { text?: string };
          setStage(d?.text ?? '');
        } else if (ev.event === 'outline') {
          setOutline(ev.data as Record<string, unknown>);
        } else if (ev.event === 'gates') {
          const d = ev.data as { gates?: QualityGate[]; passed?: boolean };
          setGates(d?.gates ?? []);
        } else if (ev.event === 'done') {
          toast.success('骨架五件套已生成并落盘');
        } else if (ev.event === 'error') {
          setError(String(ev.data ?? '生成失败'));
        }
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') setError(err?.message ?? '生成中断');
    } finally {
      abortRef.current = null;
      setGenerating(false);
      setStage('');
    }
  };

  const handleAbort = () => abortRef.current?.abort();

  const outlineEntries = outline
    ? Object.entries(outline).filter(([, v]) => typeof v === 'string' || typeof v === 'number' || Array.isArray(v))
    : [];

  return (
    <div className="lab-studio">
      <div className="lab-studio-bar">
        <button className="lab-back" onClick={onBack}>← 实验室</button>
        <div className="lab-studio-title">
          <span className="lab-studio-name">短剧改编</span>
          <span className="lab-studio-note">一句话要求 → 骨架五件套 → 逐集写剧本</span>
        </div>
      </div>

      <div className="lab-studio-body">
        <div className="lab-script-form">
          <div className="lab-script-row">
            <span className="lab-script-label">剧名</span>
            <input
              className="lab-input"
              placeholder="留空则由 AI 从要求里取名"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={generating}
            />
            <span className="lab-script-label">集数</span>
            <input
              className="lab-input lab-input-num"
              type="number"
              min={5}
              max={120}
              value={episodes}
              onChange={(e) => setEpisodes(Number(e.target.value))}
              disabled={generating}
            />
            <button className="lab-btn lab-btn-primary" onClick={handleGenerate} disabled={generating}>
              {generating ? <Loader2 size={13} className="lab-spin" /> : <Clapperboard size={13} />}
              {generating ? '生成中…' : '生成骨架'}
            </button>
            {generating && (
              <button className="lab-btn lab-btn-danger" onClick={handleAbort}>
                <Square size={11} /> 停止
              </button>
            )}
          </div>
          <textarea
            className="lab-script-prompt"
            placeholder={'写一句改编要求，例如：\n把《活着》改编成竖屏短剧，每集一个强钩子，保留原著苦难底色但节奏加快，主角改名为阿福。'}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={4}
            disabled={generating}
          />
          {generating && stage && (
            <div className="lab-gen-scenes-hint">
              <Loader2 size={14} className="lab-spin" />
              {stage}
            </div>
          )}
          {error && <div className="lab-error">{error}</div>}
        </div>

        {/* 质量门 */}
        {gates && (
          <div className="lab-gates">
            <div className="lab-scenes-head">
              <span className="lab-scenes-title">质量门</span>
            </div>
            {gates.map((g) => (
              <div key={g.name} className={`lab-gate ${g.ok ? 'lab-gate-ok' : 'lab-gate-bad'}`}>
                {g.ok ? <ShieldCheck size={14} /> : <ShieldX size={14} />}
                <span className="lab-gate-name">{g.name}</span>
                <span className="lab-gate-detail">{g.detail}</span>
              </div>
            ))}
          </div>
        )}

        {/* 骨架五件套 */}
        {outline && outlineEntries.length > 0 && (
          <div className="lab-outline">
            {outlineEntries.map(([key, value]) => (
              <div key={key} className="lab-outline-block">
                <div className="lab-scenes-head">
                  <span className="lab-scenes-title">{key}</span>
                </div>
                {Array.isArray(value) ? (
                  <div className="lab-scenes-list">
                    {value.slice(0, 8).map((item, i) => (
                      <div key={i} className="lab-scene-card">
                        <span className="lab-scene-no">{String(i + 1).padStart(2, '0')}</span>
                        <p className="lab-scene-text">
                          {typeof item === 'object' && item !== null
                            ? Object.entries(item as Record<string, unknown>)
                                .map(([k, v]) => `${k}：${String(v)}`)
                                .join('　')
                            : String(item)}
                        </p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="lab-outline-text">{String(value)}</p>
                )}
              </div>
            ))}
            {storyId != null && (
              <button className="lab-btn lab-btn-primary lab-outline-go" onClick={() => onOpenScript(storyId)}>
                去写作页逐集写剧本 <ArrowRight size={13} />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
