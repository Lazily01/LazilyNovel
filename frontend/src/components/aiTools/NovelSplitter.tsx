/**
 * 小说拆书：贴一段文本，AI 拆出大纲 + 人物 + 风格 + 节奏。
 *
 * 复用 streamAIAssist 端点。这里走"AI 一次性输出 markdown 报告"的思路，
 * 因为拆书的输出本来就是给人看的可读报告（不需要结构化数据）。
 *
 * 后续 V2 可以接 backend 的 novel_split_service 先本地切章再喂给 AI 减少 token，
 * 但当前实现的核心路径已通：贴 → AI → markdown 拆解 + 复制。
 */
import { useRef, useState } from 'react';
import { Scissors, Loader2, StopCircle, Copy, FileText, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import { streamAIAssist } from '../../api';

const MAX_INPUT_CHARS = 50_000;

function buildPrompt(text: string, depth: 'lite' | 'full'): string {
  const truncated = text.length > MAX_INPUT_CHARS ? text.slice(0, MAX_INPUT_CHARS) : text;
  const truncNote =
    text.length > MAX_INPUT_CHARS
      ? `\n（注意：原文过长，仅取前 ${MAX_INPUT_CHARS} 字分析）\n`
      : '';
  if (depth === 'lite') {
    return [
      '请帮我拆解以下小说片段。严格按 markdown 格式输出，不要任何额外说明。',
      truncNote,
      '## 一句话概述',
      '（不超过 50 字）',
      '## 主要人物',
      '- 角色 A：身份 + 一句话特征',
      '- 角色 B：…',
      '## 核心冲突',
      '（这段文字的主要矛盾）',
      '## 写作风格',
      '（语言节奏、视角、修辞特点；3-5 句）',
      '',
      '小说原文：',
      '```',
      truncated,
      '```',
    ].join('\n');
  }
  return [
    '请深度拆解以下小说片段，严格按 markdown 格式输出，不要任何额外说明。',
    truncNote,
    '## 一句话概述',
    '（不超过 80 字）',
    '## 三幕结构',
    '### 开端',
    '（开头铺设的世界观、人物处境、引发事件，3-5 句）',
    '### 发展',
    '（关键冲突如何升级，重要转折，5-8 句）',
    '### 结局',
    '（结果与余韵，2-4 句）',
    '## 主要人物',
    '- **角色 A**：身份 / 性格关键词 / 在本段中的功能',
    '- **角色 B**：…',
    '## 人物关系',
    '（角色之间的关键互动，谁推动了谁）',
    '## 核心冲突',
    '（外在冲突 + 内在冲突）',
    '## 伏笔与悬念',
    '- 伏笔 1：（哪里埋的，可能的回收方向）',
    '- 伏笔 2：…',
    '## 写作风格',
    '（视角 / 节奏 / 语言密度 / 修辞特点）',
    '## 适合的读者',
    '（这段文字最可能打动谁）',
    '',
    '小说原文：',
    '```',
    truncated,
    '```',
  ].join('\n');
}

export default function NovelSplitter() {
  const [input, setInput] = useState('');
  const [depth, setDepth] = useState<'lite' | 'full'>('lite');
  const [output, setOutput] = useState('');
  const [busy, setBusy] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);

  const inputCount = input.length;
  const truncated = inputCount > MAX_INPUT_CHARS;

  const generate = () => {
    if (!input.trim()) {
      toast.info('先粘贴小说片段');
      return;
    }
    setOutput('');
    setBusy(true);
    let collected = '';
    const ctrl = streamAIAssist({
      action: 'continue',
      text: buildPrompt(input, depth),
      onDelta: (d) => {
        collected += d;
        setOutput(collected);
      },
      onDone: () => {
        setBusy(false);
        ctrlRef.current = null;
      },
      onError: (msg) => {
        setBusy(false);
        ctrlRef.current = null;
        toast.error('拆书失败', { description: msg });
      },
    });
    ctrlRef.current = ctrl;
  };

  const stop = () => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setBusy(false);
  };

  const reset = () => {
    stop();
    setInput('');
    setOutput('');
  };

  const copy = async () => {
    if (!output.trim()) return;
    try {
      await navigator.clipboard.writeText(output.trim());
      toast.success('已复制');
    } catch {
      toast.error('复制失败');
    }
  };

  return (
    <div className="h-full flex flex-col gap-4 px-2 pb-4 min-h-0">
      {/* 输入区 */}
      <div className="rounded-2xl border border-stone-200 bg-stone-50/50 p-5 shrink-0">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Scissors size={16} className="text-amber-700" />
            <h2 className="text-sm font-bold text-stone-800">小说拆书</h2>
            <span className="text-[10px] text-stone-400">贴文本 → AI 拆出大纲 / 人物 / 风格</span>
          </div>
          {(input || output) && (
            <button
              onClick={reset}
              className="inline-flex items-center gap-1 text-xs text-stone-500 hover:text-stone-900 transition"
            >
              <RotateCcw size={11} /> 重新开始
            </button>
          )}
        </div>

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <label className="text-xs font-medium text-stone-500">小说片段</label>
            <span
              className={`text-[10px] tabular-nums ${
                truncated ? 'text-rose-500' : 'text-stone-400'
              }`}
            >
              {inputCount.toLocaleString()} / {MAX_INPUT_CHARS.toLocaleString()}{' '}
              {truncated && '· 超长部分会被截断'}
            </span>
          </div>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="把要分析的小说原文粘贴在这里…&#10;&#10;一章、几章、整本短篇都可以；超过 5 万字会自动截断前 5 万字。"
            rows={8}
            disabled={busy}
            className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-amber-400 focus:ring-2 focus:ring-amber-200/40 disabled:opacity-60 resize-y font-mono"
          />
        </div>

        {/* 深度选择 + 按钮 */}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-lg border border-stone-200 bg-white p-0.5">
            <button
              onClick={() => setDepth('lite')}
              disabled={busy}
              className={`px-3 py-1.5 rounded-md text-xs font-medium transition ${
                depth === 'lite' ? 'bg-amber-100 text-amber-900' : 'text-stone-500 hover:text-stone-900'
              }`}
            >
              快速版
            </button>
            <button
              onClick={() => setDepth('full')}
              disabled={busy}
              className={`px-3 py-1.5 rounded-md text-xs font-medium transition ${
                depth === 'full' ? 'bg-amber-100 text-amber-900' : 'text-stone-500 hover:text-stone-900'
              }`}
            >
              深度版
            </button>
          </div>
          <button
            onClick={busy ? stop : generate}
            disabled={!busy && !input.trim()}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition disabled:opacity-30 disabled:cursor-not-allowed ${
              busy
                ? 'bg-rose-500 hover:bg-rose-600 text-white'
                : 'bg-amber-600 hover:bg-amber-700 text-white'
            }`}
          >
            {busy ? (
              <>
                <StopCircle size={14} /> 停止
              </>
            ) : (
              <>
                <Scissors size={14} /> 开始拆解
              </>
            )}
          </button>
          {!busy && output.trim() && (
            <button
              onClick={copy}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium border border-stone-200 text-stone-600 hover:bg-stone-100 transition"
            >
              <Copy size={14} /> 复制结果
            </button>
          )}
        </div>
      </div>

      {/* 输出区 */}
      <div className="flex-1 min-h-0 flex flex-col">
        <div className="flex items-center gap-2 mb-2">
          <FileText size={14} className="text-stone-400" />
          <h3 className="text-sm font-semibold text-stone-700">拆解结果</h3>
        </div>
        <div className="flex-1 overflow-y-auto rounded-2xl border border-stone-200 bg-white p-5">
          {!output && !busy && (
            <div className="text-center text-stone-400 py-10 text-xs">
              贴入小说片段，选择「快速版」或「深度版」，点开始
            </div>
          )}
          {!output && busy && (
            <div className="text-center text-stone-400 py-10 inline-flex w-full items-center justify-center gap-2">
              <Loader2 size={14} className="animate-spin" /> AI 正在拆解…
            </div>
          )}
          {output && (
            <pre className="whitespace-pre-wrap text-sm text-stone-800 leading-relaxed font-sans">
              {output}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
}
