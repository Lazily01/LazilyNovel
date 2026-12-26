import { useEffect, useRef, useState } from 'react';
import { BookOpen, Check, ChevronDown, FileText, Loader2, X } from 'lucide-react';
import { toast } from 'sonner';
import type { WritingPack } from '../../../lib/api/writingPacks';
import { extractStyle } from '../../../lib/api/writingContext';

interface StyleMatchPickerProps {
  showExcerpt?: boolean;
  onExtractingChange?: (busy: boolean) => void;
  style: string;
  stylePackId: string;
  stylePacks: WritingPack[];
  activeStylePack?: WritingPack;
  customStyleConstraint: Record<string, unknown> | null;
  onSelectPack: (pack: WritingPack) => void;
  onClearPack: () => void;
  onCustomStyleChange: (constraint: Record<string, unknown> | null) => void;
}

export default function StyleMatchPicker({
  style,
  showExcerpt = true,
  onExtractingChange,
  stylePackId,
  stylePacks,
  activeStylePack,
  customStyleConstraint,
  onSelectPack,
  onClearPack,
  onCustomStyleChange,
}: StyleMatchPickerProps) {
  const [mode, setMode] = useState<'preset' | 'sample'>(customStyleConstraint ? 'sample' : 'preset');
  const [showAllPacks, setShowAllPacks] = useState(false);
  const [sampleText, setSampleText] = useState('');
  const [extracting, setExtracting] = useState(false);
  // 提取请求序号：切换预设/清除配方/卸载后旧响应必须丢弃，避免把旧样章配方写回
  const extractSeq = useRef(0);
  const sampleTextRef = useRef('');
  sampleTextRef.current = sampleText;

  useEffect(() => {
    onExtractingChange?.(extracting);
  }, [extracting, onExtractingChange]);
  useEffect(() => () => {
    extractSeq.current += 1;
    onExtractingChange?.(false);
  }, [onExtractingChange]);

  const featuredPacks = stylePacks.filter((p) => p.featured);
  const primaryPacks = featuredPacks.length > 0
    ? featuredPacks
    : stylePacks.filter((p) => p.layer === 'voice');
  const extraPacks = stylePacks.filter((p) => !primaryPacks.some((m) => m.id === p.id));
  const selectedInExtra = Boolean(activeStylePack && extraPacks.some((p) => p.id === activeStylePack.id));
  const visibleExtra = showAllPacks || selectedInExtra ? extraPacks : [];

  const plainChars = sampleText.replace(/\s+/g, '').length;

  const invalidateExtract = () => {
    extractSeq.current += 1;
    setExtracting(false);
  };

  const handleExtract = async () => {
    if (plainChars < 50) {
      toast.info('请至少粘贴 50 字小说正文，懒懒才能看出它的文风节奏');
      return;
    }
    const requestId = ++extractSeq.current;
    const snapshot = sampleText.trim();
    setExtracting(true);
    try {
      const res = await extractStyle(snapshot);
      if (requestId !== extractSeq.current || sampleTextRef.current.trim() !== snapshot) return;
      if (!res.ok || !res.constraint) {
        toast.error(res.error || '样章文风提取失败，请换一段或稍后重试');
        return;
      }
      // 样章文风与预设包互斥：清掉旧预设，避免把样章挂到无关包名下
      onClearPack();
      onCustomStyleChange(res.constraint as Record<string, unknown>);
      toast.success('已从你的样章提取文风配方');
    } catch (err) {
      if (requestId !== extractSeq.current) return;
      toast.error('提取失败', { description: err instanceof Error ? err.message : '请检查网络或模型设置' });
    } finally {
      if (requestId === extractSeq.current) setExtracting(false);
    }
  };

  return (
    <div className="hwz-style-picker">
      <div className="hwz-style-picker-head">
        <div className="hwz-style-mode-tabs" role="tablist" aria-label="文风选择方式">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'preset'}
            className={`hwz-style-tab${mode === 'preset' ? ' on' : ''}`}
            onClick={() => { invalidateExtract(); setMode('preset'); }}
          >
            <BookOpen size={12} /> 精选声线
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'sample'}
            className={`hwz-style-tab${mode === 'sample' ? ' on' : ''}`}
            onClick={() => setMode('sample')}
          >
            <FileText size={12} /> 贴样章学文风
          </button>
        </div>
        {customStyleConstraint && (
          <span className="hwz-style-badge">
            <Check size={11} /> 已载入样章配方：{String(customStyleConstraint.tone || '自定义文风')}
          </span>
        )}
      </div>

      {mode === 'preset' ? (
        <div className="space-y-2">
          {stylePacks.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {primaryPacks.map((pack) => {
                const on = !customStyleConstraint && (stylePackId === pack.id || style === pack.name);
                return (
                  <button
                    key={pack.id}
                    type="button"
                    aria-pressed={on}
                    className={`hwz-tag${on ? ' on' : ''}`}
                    onClick={() => {
                      invalidateExtract();
                      onCustomStyleChange(null);
                      onSelectPack(pack);
                    }}
                  >
                    {pack.name}
                  </button>
                );
              })}
              {extraPacks.length > 0 && (
                <button
                  type="button"
                  className="hwz-tag"
                  onClick={() => setShowAllPacks((v) => !v)}
                >
                  {showAllPacks ? '收起其余文风' : `更多细分题材 (${extraPacks.length})`}
                  <ChevronDown
                    size={12}
                    className={`ml-0.5 inline transition-transform ${showAllPacks ? 'rotate-180' : ''}`}
                  />
                </button>
              )}
              {(style || stylePackId) && !customStyleConstraint && (
                <button
                  type="button"
                  className="text-[11px] text-stone-400 underline-offset-2 hover:text-stone-600 hover:underline"
                  onClick={onClearPack}
                >
                  不指定
                </button>
              )}
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <span className="hwz-tag on">{style || '通用'}</span>
              <span className="hwz-note">按题材/读者/平台自动推荐；正式开写前可在底部改「写章文风」</span>
            </div>
          )}

          {visibleExtra.length > 0 && (
            <div className="flex flex-wrap gap-1.5 rounded-lg border border-stone-200/80 bg-stone-50/70 p-2">
              {visibleExtra.map((pack) => {
                const on = !customStyleConstraint && (stylePackId === pack.id || style === pack.name);
                return (
                  <button
                    key={pack.id}
                    type="button"
                    aria-pressed={on}
                    className={`hwz-tag${on ? ' on' : ''}`}
                    onClick={() => {
                      invalidateExtract();
                      onCustomStyleChange(null);
                      onSelectPack(pack);
                    }}
                  >
                    {pack.name}
                  </button>
                );
              })}
            </div>
          )}

          {showExcerpt && activeStylePack?.sample_excerpt && !customStyleConstraint && (
            <StyleExcerpt pack={activeStylePack} />
          )}
        </div>
      ) : (
        <div className="space-y-2 rounded-lg border border-stone-200 bg-white/80 p-3">
          <textarea
            aria-label="样章文本"
            rows={4}
            value={sampleText}
            onChange={(e) => setSampleText(e.target.value)}
            placeholder="贴一段 50～3000 字你喜欢的小说正文或自己的旧稿（例如悬疑开头/古言对话/吐槽日常），懒懒会拆出句长、对话口吻与禁忌，第 1 章直接按这个味来写…"
            className="w-full rounded-lg border border-stone-200 bg-stone-50/60 px-3 py-2 text-xs leading-relaxed text-stone-700 outline-none focus:border-[var(--c-brand)]"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-stone-400">
              当前 {plainChars} 字（建议 300～1500 字效果最好）
            </span>
            <div className="flex items-center gap-2">
              {customStyleConstraint && (
                <button
                  type="button"
                  onClick={() => { invalidateExtract(); onCustomStyleChange(null); }}
                  className="inline-flex items-center gap-1 rounded-md border border-stone-200 px-2.5 py-1 text-[11px] text-stone-500 hover:text-stone-800"
                >
                  <X size={11} /> 清除配方
                </button>
              )}
              <button
                type="button"
                disabled={extracting || plainChars < 50}
                onClick={() => { void handleExtract(); }}
                className="inline-flex items-center gap-1.5 rounded-md bg-[var(--c-brand)] px-3 py-1 text-[11px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                {extracting && <Loader2 size={12} className="animate-spin" />}
                {extracting ? '提取文风中…' : '提取文风配方'}
              </button>
            </div>
          </div>
          {customStyleConstraint && (
            <div className="rounded-lg border border-[var(--c-brand-soft)] bg-[var(--c-brand-faint)] p-2.5 text-[11px] leading-5 text-stone-700">
              <div><strong>语调：</strong>{String(customStyleConstraint.tone || '—')}</div>
              {Boolean(customStyleConstraint.pacing) && (
                <div><strong>节奏：</strong>{String(customStyleConstraint.pacing)}</div>
              )}
              {Boolean(customStyleConstraint.dialogue_style) && (
                <div><strong>对话：</strong>{String(customStyleConstraint.dialogue_style)}</div>
              )}
              {Boolean(customStyleConstraint.sentence_rhythm) && (
                <div><strong>句式：</strong>{String(customStyleConstraint.sentence_rhythm)}</div>
              )}
              {Array.isArray(customStyleConstraint.taboos) && customStyleConstraint.taboos.length > 0 && (
                <div><strong>禁忌：</strong>{customStyleConstraint.taboos.map(String).join('；')}</div>
              )}
              {(() => {
                const cal = customStyleConstraint.calibration as Record<string, unknown> | undefined;
                if (!cal || typeof cal !== 'object' || Number(cal.char_count || 0) < 50) return null;
                const avoid = Array.isArray(cal.avoid_terms) ? cal.avoid_terms.map(String).filter(Boolean) : [];
                return (
                  <div className="mt-2 border-t border-[var(--c-brand-soft)]/60 pt-1.5 space-y-1">
                    <div className="flex flex-wrap gap-1.5">
                      <span className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-stone-600">
                        段均约 {String(cal.para_len_avg ?? '—')} 字
                      </span>
                      <span className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-stone-600">
                        句均约 {String(cal.avg_sentence_len ?? '—')} 字
                      </span>
                      <span className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-stone-600">
                        对话约 {Math.round(Number(cal.dialogue_ratio || 0) * 100)}%
                      </span>
                      <span className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-stone-600">
                        比喻约 {String(cal.simile_per_1000 ?? 0)}/千字
                      </span>
                      {cal.preserves_figurative === true && (
                        <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-800">
                          保留意象（豁免自动削比喻）
                        </span>
                      )}
                    </div>
                    {avoid.length > 0 && (
                      <div className="text-[10px] text-stone-500">
                        <strong>样章零频套话（写章避用）：</strong>{avoid.join('、')}
                      </div>
                    )}
                  </div>
                );
              })()}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function StyleExcerpt({ pack }: { pack: WritingPack }) {
  return (
    <div className="hwz-style-preview-card">
      <div className="hwz-style-preview-title">
        <span>同题试读 · 雨夜敲门</span>
        {pack.voice_family_name && (
          <span className="hwz-style-family-pill">声线：{pack.voice_family_name}</span>
        )}
      </div>
      <p className="hwz-style-preview-text whitespace-pre-line">
        {pack.sample_excerpt}
      </p>
    </div>
  );
}
