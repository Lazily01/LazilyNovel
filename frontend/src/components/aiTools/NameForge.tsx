/**
 * 名字工坊：角色名 / 书名 / 招式名 / 地名 批量生成。
 *
 * 不绑定 storyId、不调图谱。复用 /api/ai/assist 端点：
 * 把"风格 + 类型 + 数量 + 自定义要求"打成 prompt 作为 text 字段，
 * 走 streamAIAssist 流式输出，前端按行解析。
 *
 * 之所以做名字工坊优先：
 * - 纯 prompt 工程，0 行 backend 代码
 * - 真正的"独立工具"特征：贴几个关键词、出结果、复制走人
 * - 写小说时高频痛点（名字想破头的场景每个作者都遇过）
 */
import { useRef, useState } from 'react';
import { Wand2, Copy, Sparkles, Loader2, StopCircle } from 'lucide-react';
import { toast } from 'sonner';
import { streamAIAssist } from '../../api';

type NameKind = 'character-cn' | 'character-fantasy' | 'book' | 'martial' | 'place';

const KINDS: {
  key: NameKind;
  label: string;
  desc: string;
  defaultStyle: string;
}[] = [
  { key: 'character-cn', label: '中式角色名', desc: '现代/古风/武侠 中文姓名', defaultStyle: '古风武侠' },
  { key: 'character-fantasy', label: '奇幻角色名', desc: '西方奇幻/二次元/异世界', defaultStyle: '北欧神话风' },
  { key: 'book', label: '书名', desc: '小说书名 / 标题', defaultStyle: '玄幻爽文' },
  { key: 'martial', label: '招式名', desc: '武功招式 / 法术 / 技能', defaultStyle: '凌厉霸气' },
  { key: 'place', label: '地名', desc: '宗门 / 城池 / 秘境 / 山河', defaultStyle: '仙侠门派' },
];

function buildPrompt(kind: NameKind, style: string, count: number, hint: string): string {
  const kindLabel = KINDS.find((k) => k.key === kind)?.label ?? '名字';
  const hintLine = hint.trim() ? `特殊要求：${hint.trim()}` : '';
  return [
    `请为我生成 ${count} 个${kindLabel}。`,
    `风格：${style.trim() || '随意'}`,
    hintLine,
    '',
    '输出格式（严格遵守，不要任何额外解释、不要序号、不要符号、不要标题）：',
    '一行一个，纯名字，名字之间用换行分隔。',
    `生成 ${count} 个：`,
  ]
    .filter(Boolean)
    .join('\n');
}

export default function NameForge() {
  const [kind, setKind] = useState<NameKind>('character-cn');
  const [style, setStyle] = useState('古风武侠');
  const [count, setCount] = useState(10);
  const [hint, setHint] = useState('');
  const [output, setOutput] = useState('');
  const [busy, setBusy] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);

  const handleKindChange = (k: NameKind) => {
    setKind(k);
    setStyle(KINDS.find((x) => x.key === k)?.defaultStyle ?? '');
  };

  const generate = () => {
    if (busy) return;
    setOutput('');
    setBusy(true);
    let collected = '';
    const ctrl = streamAIAssist({
      action: 'continue',
      text: buildPrompt(kind, style, count, hint),
      onDelta: (delta) => {
        collected += delta;
        setOutput(collected);
      },
      onDone: () => {
        setBusy(false);
        ctrlRef.current = null;
      },
      onError: (msg) => {
        setBusy(false);
        ctrlRef.current = null;
        toast.error('生成失败', { description: msg });
      },
    });
    ctrlRef.current = ctrl;
  };

  const stop = () => {
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setBusy(false);
  };

  const copyAll = async () => {
    if (!output.trim()) return;
    try {
      await navigator.clipboard.writeText(output.trim());
      toast.success('已复制到剪贴板');
    } catch {
      toast.error('复制失败，请手动选择文本');
    }
  };

  // 把结果按行拆开渲染成可单独点击复制的卡片
  const lines = output
    .split('\n')
    .map((l) => l.replace(/^[\d\.、）)\s]+/, '').trim())
    .filter(Boolean);

  return (
    <div className="h-full flex flex-col gap-4 px-2 pb-4">
      {/* 配置区 */}
      <div className="rounded-2xl border border-stone-200 bg-stone-50/50 p-5">
        <div className="flex items-center gap-2 mb-4">
          <Wand2 size={16} className="text-fuchsia-600" />
          <h2 className="text-sm font-bold text-stone-800">名字工坊</h2>
        </div>

        {/* 类型选择 */}
        <div className="mb-3">
          <label className="text-xs font-medium text-stone-500 mb-1.5 block">类型</label>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
            {KINDS.map((k) => (
              <button
                key={k.key}
                onClick={() => handleKindChange(k.key)}
                className={`px-3 py-2 rounded-lg text-xs font-medium border transition text-left ${
                  kind === k.key
                    ? 'border-fuchsia-300 bg-fuchsia-50 text-fuchsia-900'
                    : 'border-stone-200 bg-white text-stone-600 hover:border-stone-300'
                }`}
              >
                <div className="font-bold text-[12px]">{k.label}</div>
                <div className="text-[10px] text-stone-400 mt-0.5 line-clamp-1">{k.desc}</div>
              </button>
            ))}
          </div>
        </div>

        {/* 风格 + 数量 + 备注 */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div>
            <label className="text-xs font-medium text-stone-500 mb-1 block">风格</label>
            <input
              type="text"
              value={style}
              onChange={(e) => setStyle(e.target.value)}
              placeholder="如：古风、奇幻、现代"
              className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-fuchsia-400 focus:ring-2 focus:ring-fuchsia-200/40"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-stone-500 mb-1 block">数量</label>
            <input
              type="number"
              min={1}
              max={50}
              value={count}
              onChange={(e) => setCount(Math.max(1, Math.min(50, Number(e.target.value) || 10)))}
              className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-fuchsia-400 focus:ring-2 focus:ring-fuchsia-200/40"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-stone-500 mb-1 block">特殊要求（可选）</label>
            <input
              type="text"
              value={hint}
              onChange={(e) => setHint(e.target.value)}
              placeholder="如：含金属字 / 三个字 / 男性"
              className="w-full text-sm px-3 py-2 rounded-lg border border-stone-200 bg-white outline-none focus:border-fuchsia-400 focus:ring-2 focus:ring-fuchsia-200/40"
            />
          </div>
        </div>

        {/* 按钮 */}
        <div className="mt-4 flex gap-2">
          <button
            onClick={busy ? stop : generate}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition ${
              busy ? 'bg-rose-500 hover:bg-rose-600 text-white' : 'bg-fuchsia-500 hover:bg-fuchsia-600 text-white'
            }`}
          >
            {busy ? (
              <>
                <StopCircle size={14} /> 停止
              </>
            ) : (
              <>
                <Sparkles size={14} /> 生成 {count} 个
              </>
            )}
          </button>
          {!busy && lines.length > 0 && (
            <button
              onClick={copyAll}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium border border-stone-200 text-stone-600 hover:bg-stone-100 transition"
            >
              <Copy size={14} /> 复制全部
            </button>
          )}
        </div>
      </div>

      {/* 结果区 */}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {busy && lines.length === 0 && (
          <div className="text-center text-stone-400 mt-8 inline-flex w-full items-center justify-center gap-2">
            <Loader2 size={14} className="animate-spin" /> 正在生成…
          </div>
        )}
        {!busy && lines.length === 0 && (
          <div className="text-center text-stone-400 mt-8 text-xs">
            选好类型 / 风格 / 数量，点「生成」开始
          </div>
        )}
        {lines.length > 0 && (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
            {lines.map((name, i) => (
              <NameCard key={`${name}-${i}`} name={name} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function NameCard({ name }: { name: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(name);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error('复制失败');
    }
  };
  return (
    <button
      onClick={handleCopy}
      className={`group relative px-3 py-2.5 rounded-lg border transition text-left ${
        copied
          ? 'border-emerald-300 bg-emerald-50 text-emerald-900'
          : 'border-stone-200 bg-white hover:border-fuchsia-300 hover:shadow-sm'
      }`}
      title="点击复制"
    >
      <div className="text-sm font-medium text-stone-800 truncate">{name}</div>
      <Copy
        size={11}
        className={`absolute top-2 right-2 transition ${
          copied ? 'text-emerald-500' : 'text-stone-300 group-hover:text-fuchsia-500'
        }`}
      />
      {copied && <div className="text-[10px] text-emerald-600 mt-0.5">已复制</div>}
    </button>
  );
}
