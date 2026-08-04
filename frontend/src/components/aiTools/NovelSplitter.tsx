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
import { Scissors, Loader2, StopCircle, Copy, FileText, RotateCcw, Palette, Save } from 'lucide-react';
import { toast } from 'sonner';
import { streamAIAssist } from '../../api';
import { listStories, setStyleConstraint, type Story, type StyleConstraint } from '../../lib/api';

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

  // 文风提取状态
  const [styleBusy, setStyleBusy] = useState(false);
  const [styleResult, setStyleResult] = useState<StyleConstraint | null>(null);
  const [stories, setStories] = useState<Story[]>([]);
  const [targetStoryId, setTargetStoryId] = useState<number | ''>('');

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

  // 提取文风配方
  const extractStyle = async () => {
    if (!input.trim()) {
      toast.info('先粘贴小说片段');
      return;
    }
    setStyleBusy(true);
    setStyleResult(null);
    try {
      // 用任意一个 story 做提取载体（后端 PUT 支持 text 提取）
      // 但这里我们只做提取，不保存，所以用临时 storyId=0 不行
      // 改为直接调一个 story 的 PUT 接口，传 text 提取，然后展示结果
      // 实际上我们需要一个独立的提取接口——但后端 PUT 已支持 text 提取
      // 先加载 stories 列表供用户选择保存目标
      const storyList = await listStories();
      setStories(storyList);
      if (storyList.length === 0) {
        toast.error('没有可保存的作品，请先创建一部作品');
        setStyleBusy(false);
        return;
      }
      // 用第一个 story 做提取（只是提取，后面用户选择保存目标）
      const res = await setStyleConstraint(storyList[0].id, { text: input });
      if (res.ok && res.constraint) {
        setStyleResult(res.constraint);
        setTargetStoryId(storyList[0].id);
        toast.success('文风配方提取成功');
      } else {
        toast.error('提取失败', { description: res.error || '未知错误' });
      }
    } catch (e) {
      toast.error('提取失败', { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setStyleBusy(false);
    }
  };

  // 保存文风到指定作品
  const saveStyleToStory = async () => {
    if (!styleResult || !targetStoryId) return;
    try {
      const res = await setStyleConstraint(Number(targetStoryId), { constraint: styleResult });
      if (res.ok) {
        toast.success('文风配方已保存到作品');
      } else {
        toast.error('保存失败');
      }
    } catch (e) {
      toast.error('保存失败', { description: e instanceof Error ? e.message : String(e) });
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
          {!busy && input.trim() && (
            <button
              onClick={extractStyle}
              disabled={styleBusy}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium border border-violet-200 text-violet-700 hover:bg-violet-50 transition disabled:opacity-40"
            >
              {styleBusy ? <Loader2 size={14} className="animate-spin" /> : <Palette size={14} />}
              提取文风配方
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
          {!output && !busy && !styleResult && (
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

          {/* 文风配方卡片 */}
          {styleResult && (
            <div className="mt-4 rounded-xl border border-violet-200 bg-violet-50/50 p-4">
              <div className="flex items-center gap-2 mb-3">
                <Palette size={14} className="text-violet-600" />
                <span className="text-sm font-bold text-violet-800">文风配方</span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                {styleResult.tone && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">语调</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.tone}</p>
                  </div>
                )}
                {styleResult.pacing && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">节奏</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.pacing}</p>
                  </div>
                )}
                {styleResult.pov && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">视角</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.pov}</p>
                  </div>
                )}
                {styleResult.dialogue_style && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">对话风格</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.dialogue_style}</p>
                  </div>
                )}
                {styleResult.description_density && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">描写密度</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.description_density}</p>
                  </div>
                )}
                {styleResult.sentence_rhythm && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2">
                    <span className="font-medium text-violet-600">句式节奏</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.sentence_rhythm}</p>
                  </div>
                )}
                {styleResult.taboos && styleResult.taboos.length > 0 && (
                  <div className="rounded-lg bg-white/80 border border-violet-100 px-3 py-2 sm:col-span-2">
                    <span className="font-medium text-violet-600">禁忌</span>
                    <p className="text-stone-700 mt-0.5">{styleResult.taboos.join('；')}</p>
                  </div>
                )}
              </div>
              {/* 保存到作品 */}
              <div className="mt-3 flex items-center gap-2">
                <select
                  value={targetStoryId}
                  onChange={(e) => setTargetStoryId(e.target.value ? Number(e.target.value) : '')}
                  className="text-xs rounded-lg border border-violet-200 bg-white px-2 py-1.5 outline-none focus:border-violet-400"
                >
                  <option value="">选择作品…</option>
                  {stories.map((s) => (
                    <option key={s.id} value={s.id}>{s.title || `作品 #${s.id}`}</option>
                  ))}
                </select>
                <button
                  onClick={saveStyleToStory}
                  disabled={!targetStoryId}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-violet-600 text-white hover:bg-violet-700 transition disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <Save size={12} /> 保存到作品
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
