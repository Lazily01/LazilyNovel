/**
 * 六阶段创作工作流页（借鉴 novel-writer 完整方法论）。
 *
 * 阶段：需求采集 → 角色 DNA → 故事大纲 → 情绪节拍 → 正文创作 → 分层润色。
 * 方法论 checklist 从 novel-writer 的 references（planning / commercial-mode /
 * shuanwen-tech / writing-and-revision）提炼，固化在页面上；创作材料存后端 craft_docs。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  Check,
  ClipboardList,
  Globe,
  ListTree,
  Loader2,
  PenLine,
  Sparkles,
  UserRound,
  Wand2,
} from 'lucide-react';
import {
  listChapters,
  updateChapterContent,
  type Chapter,
  type Story,
} from '../../api';
import { getOutline } from '../../lib/api/outlines';
import {
  fetchCraftDoc,
  runLayeredRevision,
  saveCraftDoc,
  type CraftKind,
} from '../../lib/api/craft';
import { Spinner } from '../market/loading';

interface Props {
  story: Story;
  onBack: () => void;
  /** 打开写作页（阶段五跳转） */
  onOpenWriter: () => void;
  /** 打开世界观（作品分析） */
  onOpenWorld: () => void;
  onOpenApiKey: () => void;
}

const STAGES: { key: string; label: string; icon: React.ComponentType<{ size?: number }> }[] = [
  { key: 'confirm', label: '需求采集', icon: ClipboardList },
  { key: 'dna', label: '角色 DNA', icon: UserRound },
  { key: 'outline', label: '故事大纲', icon: ListTree },
  { key: 'beats', label: '情绪节拍', icon: Activity },
  { key: 'draft', label: '正文创作', icon: PenLine },
  { key: 'revise', label: '分层润色', icon: Wand2 },
];

// ─── 方法论清单（从 novel-writer references 提炼） ────────

const DNA_REQUIREMENTS = [
  '基本信息：姓名、年龄、身份',
  '童年或过去的 1~2 个具体事件',
  '核心恐惧、内心渴望，及二者如何驱动行为',
  '说话节奏、判断方式、可观察的小动作',
  '标志性动作：放松 / 紧绷 / 失控三种变体（同章最多一次）',
  '商业网文：反派轻蔑台词习惯、配角反馈功能',
  '1~2 名具名情绪代理人（激动时的称呼、口头禅、动作）',
  '主角固定感知清单：紧张时 2~3 个身体反应 + 内心独白语气',
];

const DNA_TEMPLATE = `# 角色 DNA 档案

## 主角：{主角名}
- 基本信息：年龄 / 身份
- 过去事件：
  1. {事件一}
  2. {事件二}
- 核心恐惧：{恐惧} → 如何驱动行为
- 内心渴望：{渴望} → 如何驱动行为
- 说话节奏：{短句 / 反问 / 口头禅}
- 标志性动作（放松 / 紧绷 / 失控）：
  - 放松：{动作}
  - 紧绷：{动作}
  - 失控：{动作}
- 身体感知清单：紧张时 {2~3 个反应}，饿 / 疼 / 怕时的直接感觉
- 内心独白语气：{一句话描述}

## 反派：{反派名}
- 轻蔑表达习惯：{固定台词句式}

## 配角与情绪代理人
- {配角名}：反馈功能（震惊 / 传播 / 嫉妒 / 认可）；激动时称呼 {称呼}，口头禅 {口头禅}

## 女主 / 关键人物
- {名字}：{与主角的关系与冲突类型}`;

const BEATS_TEMPLATE = `# 情绪节拍表

> 商业网文：锯齿上行情绪曲线，首章强度 ≥7；章末钩子在「悬念揭示 / 危机逼近 / 选择两难 / 身份反转 / 目标升级 / 情绪决裂」间轮换，不连续两章同款，不用「他不知道的是」式悬念。

## 第1章（目标 {字数} 字 · 视角：{视角}）
- 核心事件：
- 起始情绪 {值1~10} → 结束情绪 {值1~10}
- 价值转折：
- 本章必须发生的选择 / 代价：
- 信息变化 / 人物关系变化：
- 章末钩子（具体事件）：
- 伏笔埋设 / 回收：

## 第2章
（同上结构）

## 第3章
（同上结构）`;

const GOLDEN_THREE_CHECKLIST = [
  { group: '第一章', items: ['开篇 300 字从正在发生的冲突切入，不铺垫', '300 字内 ≥2 处主角感知，800 字内 ≥1 处身体感官', '500 字内落地金手指 / 核心悬念，首现走「懵、试、爽」三拍', '章末用能力做成一件具体的事', '开篇 500 字内人名 ≤3、地名 ≤1', '拿优势前先表现普通人的弱（怕 / 疼 / 屈辱）'] },
  { group: '第二章', items: ['第一次当面打脸：轻蔑者台词 → 反差展示 → 对手失态 + 具名反馈 → 主角一句话收账'] },
  { group: '第三章', items: ['抛出第一个中期目标 + 第一个强敌'] },
];

const REVISION_LAYERS = [
  { key: 'immersive', label: '1. 代入感润色', desc: '加法：补视角感知、即时情绪、身体感官、人味句', always: true },
  { key: 'deai', label: '2. 去 AI 味润色', desc: '减法：删模具句、工整对照、机械排比、复述性心理', always: true },
  { key: 'pace', label: '3. 节奏压缩', desc: '合并重复信息、缩短无效对话、删无功能环境', always: true },
  { key: 'dialogue', label: '4. 对话优化', desc: '身份差异、潜台词、攻防，不用整齐一问一答', always: false },
  { key: 'environment', label: '5. 环境与心理', desc: '环境参与剧情；心理承担判断与欲望', always: false },
];

// ─── 主组件 ────────────────────────────────────────────

export default function WorkflowPage({ story, onBack, onOpenWriter, onOpenWorld, onOpenApiKey }: Props) {
  const [stageIdx, setStageIdx] = useState(0);

  return (
    <div className="h-screen flex flex-col bg-[var(--c-bg)] text-stone-800 p-4">
      <div className="flex-1 min-h-0 flex flex-col rounded-xl bg-[var(--c-surface)] border border-stone-200/80 shadow-sm overflow-hidden">
        {/* 头部 */}
        <div className="px-6 pt-4 pb-3 border-b border-stone-100 shrink-0">
          <div className="flex items-center gap-3">
            <button onClick={onBack} className="ghost-button inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
              <ArrowLeft size={13} /> 返回
            </button>
            <h1 className="font-display text-lg font-bold text-stone-900">创作工作流</h1>
            <button onClick={onOpenWorld} className="ghost-button inline-flex items-center gap-1.5 px-3 py-1.5 text-xs">
              <Globe size={13} /> 世界观
            </button>
            <span className="text-xs text-stone-400 truncate">《{story.title}》</span>
          </div>

          {/* 六阶段步骤条 */}
          <div className="flex items-start mt-4 px-1">
            {STAGES.map((s, i) => {
              const Icon = s.icon;
              const state = i < stageIdx ? 'done' : i === stageIdx ? 'current' : 'todo';
              return (
                <div key={s.key} className="flex-1 flex flex-col items-center relative">
                  {i > 0 && (
                    <div className={`absolute top-[15px] left-[-50%] right-[50%] h-0.5 ${i <= stageIdx ? 'bg-emerald-300' : 'bg-stone-200'}`} />
                  )}
                  <button
                    onClick={() => setStageIdx(i)}
                    className={`relative z-10 flex h-[30px] w-[30px] items-center justify-center rounded-full border-2 transition-all ${
                      state === 'done'
                        ? 'bg-emerald-500 border-emerald-500 text-white'
                        : state === 'current'
                          ? 'bg-white border-emerald-500 text-emerald-600 shadow-[0_0_0_4px_rgba(16,185,129,0.15)]'
                          : 'bg-white border-stone-200 text-stone-300'
                    }`}
                  >
                    {state === 'done' ? <Check size={13} strokeWidth={3} /> : <Icon size={13} />}
                  </button>
                  <span className={`mt-1.5 text-[11px] ${state === 'current' ? 'text-emerald-700 font-bold' : state === 'done' ? 'text-stone-600' : 'text-stone-300'}`}>
                    {s.label}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        {/* 阶段内容 */}
        <div className="flex-1 min-h-0 overflow-y-auto p-5">
          {stageIdx === 0 && <ConfirmStage story={story} onDone={() => setStageIdx(1)} />}
          {stageIdx === 1 && <DnaStage story={story} />}
          {stageIdx === 2 && <OutlineStage story={story} />}
          {stageIdx === 3 && <BeatsStage story={story} />}
          {stageIdx === 4 && <DraftStage story={story} onOpenWriter={onOpenWriter} />}
          {stageIdx === 5 && <ReviseStage story={story} onOpenApiKey={onOpenApiKey} />}
        </div>
      </div>
    </div>
  );
}

// ─── 通用：方法论侧栏 + 内容区 ──────────────────────────

function StageShell({
  guide,
  children,
}: {
  guide: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="grid lg:grid-cols-[280px_minmax(0,1fr)] gap-5 items-start animate-fade-in">
      <div className="rounded-xl border border-stone-200/80 bg-white p-4">
        {guide}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function GuideTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="text-[13px] font-bold text-stone-800 mb-2.5">{children}</h3>;
}

function GuideList({ items }: { items: string[] }) {
  return (
    <ul className="space-y-1.5">
      {items.map((it) => (
        <li key={it} className="text-[11.5px] text-stone-500 leading-5 flex gap-1.5">
          <span className="text-emerald-500 mt-0.5 shrink-0">·</span>
          {it}
        </li>
      ))}
    </ul>
  );
}

// ─── 文档编辑卡（自动保存 + 插入模板） ──────────────────

function DocEditor({
  story,
  kind,
  template,
  height = '420px',
}: {
  story: Story;
  kind: CraftKind;
  template: string;
  height?: string;
}) {
  const [content, setContent] = useState<string | null>(null);
  const [saving, setSaving] = useState<'idle' | 'saving' | 'saved'>('idle');
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const doc = await fetchCraftDoc(story.id, kind);
        if (!cancelled && doc.content) {
          setContent(doc.content);
        } else if (!cancelled) {
          setContent(template);
        }
      } catch {
        if (!cancelled) setContent(template);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [story.id, kind]);

  const persist = useCallback(
    (value: string) => {
      setSaving('saving');
      void saveCraftDoc(story.id, kind, value)
        .then(() => setSaving('saved'))
        .catch((err: unknown) => {
          setSaving('idle');
          toast.error('保存失败', { description: err instanceof Error ? err.message : '未知错误' });
        });
    },
    [story.id, kind],
  );

  const handleChange = (value: string) => {
    setContent(value);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => persist(value), 1200);
  };

  if (content === null) {
    return (
      <div className="rounded-xl border border-stone-200/80 bg-white p-6 flex items-center justify-center gap-2 text-[13px] text-stone-400">
        <Loader2 size={14} className="animate-spin" /> 加载创作材料…
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-stone-200/80 bg-white overflow-hidden">
      <div className="px-4 py-2.5 border-b border-stone-100 flex items-center justify-between">
        <span className="text-[11px] text-stone-400">
          {saving === 'saving' ? '保存中…' : saving === 'saved' ? '已自动保存' : '自动保存（1.2s 防抖）'}
        </span>
        <button
          onClick={() => {
            if (saveTimer.current) clearTimeout(saveTimer.current);
            persist(content);
          }}
          className="text-[11px] px-2.5 py-1 rounded-md border border-stone-200 text-stone-500 hover:border-emerald-300 hover:text-emerald-700 transition"
        >
          立即保存
        </button>
      </div>
      <textarea
        value={content}
        onChange={(e) => handleChange(e.target.value)}
        style={{ height }}
        className="w-full resize-y p-4 font-mono text-[12px] leading-6 text-stone-700 focus:outline-none bg-transparent"
        spellCheck={false}
      />
    </div>
  );
}

// ═══════════════ 阶段 1：需求采集（确认表） ═══════════════

function ConfirmStage({ story, onDone }: { story: Story; onDone: () => void }) {
  const [saved, setSaved] = useState(false);
  const initial = useMemo(() => {
    const fields = story.description?.split('\n\n') ?? [];
    return {
      platform: '番茄',
      genre: story.genre || '',
      hook: fields[0] || '',
      hero: fields[1]?.replace('主角反差：', '') || '',
      golden: fields[2]?.replace('金手指：', '') || '',
      words: '2500',
    };
  }, [story]);
  const [form, setForm] = useState(initial);

  const save = useCallback(async () => {
    const md = [
      '# 故事规划确认表',
      '',
      `- 书名：${story.title}`,
      `- 平台 / 赛道：${form.platform}`,
      `- 类型：${form.genre || '（待定）'}`,
      `- 一句话卖点：${form.hook || '（待定）'}`,
      `- 主角与核心困境：${form.hero || '（待定）'}`,
      `- 金手指机制 / 限制 / 代价：${form.golden || '（待定）'}`,
      `- 单章目标字数：${form.words}`,
      `- 篇幅模式：长篇（≥13 章或 5 万字），按卷推进`,
      '',
      '> 平台不明时默认商业网文模式，节奏对齐黄金三章。',
    ].join('\n');
    await saveCraftDoc(story.id, 'confirmation', md);
    setSaved(true);
    toast.success('确认表已保存');
  }, [story, form]);

  const input = 'w-full h-9 rounded-lg border border-stone-200 bg-white px-3 text-[13px] text-stone-700 focus:outline-none focus:ring-2 focus:ring-emerald-200';

  return (
    <StageShell
      guide={
        <>
          <GuideTitle>需求采集（novel-writer 阶段一）</GuideTitle>
          <GuideList items={[
            '平台 / 赛道决定模式：免费阅读（番茄 / 七猫）节奏最紧，付费订阅（起点）可略慢',
            '商业网文必须明确金手指的机制、限制与代价',
            '篇幅：不超过 12 章且少于 5 万字 = 中短篇；否则长篇按卷推进',
            '用户说不清平台时默认商业网文，并在确认表中写明默认假设',
          ]} />
        </>
      }
    >
      <div className="rounded-xl border border-stone-200/80 bg-white p-5 space-y-4">
        <div className="grid md:grid-cols-2 gap-4">
          <label className="block">
            <span className="text-[11.5px] font-semibold text-stone-500">平台 / 赛道</span>
            <select value={form.platform} onChange={(e) => setForm({ ...form, platform: e.target.value })} className={input + ' mt-1'}>
              {['番茄', '七猫', '得间', '疯读', '起点', '掌阅', 'QQ阅读', '纯文学', '征文', '自留'].map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="text-[11.5px] font-semibold text-stone-500">单章目标字数</span>
            <input value={form.words} onChange={(e) => setForm({ ...form, words: e.target.value })} className={input + ' mt-1'} placeholder="2500" />
          </label>
          <label className="block md:col-span-2">
            <span className="text-[11.5px] font-semibold text-stone-500">类型（都市 / 玄幻 / 科幻…）</span>
            <input value={form.genre} onChange={(e) => setForm({ ...form, genre: e.target.value })} className={input + ' mt-1'} placeholder="都市" />
          </label>
          <label className="block md:col-span-2">
            <span className="text-[11.5px] font-semibold text-stone-500">一句话卖点（核心钩子）</span>
            <input value={form.hook} onChange={(e) => setForm({ ...form, hook: e.target.value })} className={input + ' mt-1'} placeholder="全小区都是转世大佬，只有物业经理知道他们的底细" />
          </label>
          <label className="block md:col-span-2">
            <span className="text-[11.5px] font-semibold text-stone-500">主角与核心困境</span>
            <input value={form.hero} onChange={(e) => setForm({ ...form, hero: e.target.value })} className={input + ' mt-1'} placeholder="社恐物业经理 × 掌握所有业主前世档案" />
          </label>
          <label className="block md:col-span-2">
            <span className="text-[11.5px] font-semibold text-stone-500">金手指机制 / 限制 / 代价</span>
            <textarea
              value={form.golden}
              onChange={(e) => setForm({ ...form, golden: e.target.value })}
              rows={3}
              className="w-full mt-1 rounded-lg border border-stone-200 bg-white px-3 py-2 text-[13px] text-stone-700 focus:outline-none focus:ring-2 focus:ring-emerald-200 resize-y"
              placeholder={'机制：业主档案系统（读档 / 催费 / 临时封号）\n限制：只能对欠费业主使用\n代价：每次封号，自己失去三天寿命'}
            />
          </label>
        </div>
        <div className="flex items-center gap-3 pt-1">
          <button onClick={() => void save()} className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs">
            <Check size={13} /> 保存确认表
          </button>
          <button
            onClick={onDone}
            disabled={!saved}
            className={`inline-flex items-center gap-1.5 px-4 py-2 text-xs rounded-lg transition ${
              saved
                ? 'bg-white border border-emerald-300 text-emerald-700 hover:bg-emerald-50'
                : 'bg-stone-100 text-stone-300 cursor-not-allowed'
            }`}
          >
            进入角色 DNA <ArrowRight size={13} />
          </button>
        </div>
      </div>
    </StageShell>
  );
}

// ═══════════════ 阶段 2：角色 DNA ═══════════════

function DnaStage({ story }: { story: Story }) {
  return (
    <StageShell
      guide={
        <>
          <GuideTitle>角色 DNA 要求（novel-writer 阶段二）</GuideTitle>
          <GuideList items={DNA_REQUIREMENTS} />
          <p className="text-[11px] text-stone-400 leading-5 mt-3">
            正文不得逐字复制档案措辞；标志性动作同章最多一次。档案要能从「过去经历 → 恐惧 → 渴望 → 行为」推导。
          </p>
        </>
      }
    >
      <DocEditor story={story} kind="dna" template={DNA_TEMPLATE} />
    </StageShell>
  );
}

// ═══════════════ 阶段 3：故事大纲 ═══════════════

function OutlineStage({ story }: { story: Story }) {
  const [nodes, setNodes] = useState<{ id: string; text: string; parentId: string | null; order: number }[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getOutline(story.id)
      .then((res) => {
        if (!cancelled) setNodes(res.nodes);
      })
      .catch(() => {
        if (!cancelled) setNodes([]);
      });
    return () => {
      cancelled = true;
    };
  }, [story.id]);

  return (
    <StageShell
      guide={
        <>
          <GuideTitle>黄金三章自检（commercial-mode）</GuideTitle>
          {GOLDEN_THREE_CHECKLIST.map((g) => (
            <div key={g.group} className="mb-3">
              <div className="text-[11.5px] font-bold text-emerald-700 mb-1">{g.group}</div>
              <GuideList items={g.items} />
            </div>
          ))}
          <p className="text-[11px] text-stone-400 leading-5 mt-3">
            爽点规则：每约 2000 字一个爽点（铺垫轻蔑 → 反差展示 → 当面反馈 → 主角回应），相邻爽点不同类；每卷对手层级必须升级，主角付出真实代价。
          </p>
        </>
      }
    >
      <div className="rounded-xl border border-stone-200/80 bg-white p-5">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-[13px] font-bold text-stone-800">当前大纲</h3>
          <span className="text-[11px] text-stone-400">大纲树在「长篇写作 → 设定」中编辑，这里用于对照自检</span>
        </div>
        {nodes === null ? (
          <div className="py-10 flex items-center justify-center gap-2 text-[13px] text-stone-400">
            <Loader2 size={14} className="animate-spin" /> 加载大纲…
          </div>
        ) : nodes.length === 0 ? (
          <div className="py-10 text-center text-[13px] text-stone-400">
            还没有大纲。市场扫榜建书会自动生成前 3 章大纲，或在写作页手动编写。
          </div>
        ) : (
          <ul className="space-y-2">
            {nodes.map((n) => (
              <li key={n.id} className={`flex items-start gap-2 text-[12.5px] ${n.parentId ? 'pl-6 text-stone-600' : 'font-semibold text-stone-800'}`}>
                <span className={`mt-1.5 h-1.5 w-1.5 rounded-full shrink-0 ${n.parentId ? 'bg-emerald-400' : 'bg-emerald-600'}`} />
                {n.text}
              </li>
            ))}
          </ul>
        )}
      </div>
    </StageShell>
  );
}

// ═══════════════ 阶段 4：情绪节拍表 ═══════════════

function BeatsStage({ story }: { story: Story }) {
  return (
    <StageShell
      guide={
        <>
          <GuideTitle>节拍表规则（novel-writer 阶段四）</GuideTitle>
          <GuideList items={[
            '商业网文：锯齿上行情绪曲线，首章强度 ≥7',
            '每章写清：核心事件 / 起止情绪 / 价值转折 / 选择与代价 / 信息变化 / 章末钩子具体事件',
            '章末钩子类型轮换：悬念揭示、危机逼近、选择两难、身份反转、目标升级、情绪决裂',
            '长篇先确认卷级节拍，再展开当前卷逐章节拍',
          ]} />
          <div className="mt-3 rounded-lg bg-emerald-50 p-3">
            <div className="text-[11px] font-semibold text-emerald-700 mb-1">爽感自检（shuanwen-tech 摘选）</div>
            <p className="text-[11px] text-emerald-800/80 leading-5">
              每 9000 字一次完整快感；反转前有「抑」的铺垫；打脸有利益前置因果；反派保留第二方案。
            </p>
          </div>
        </>
      }
    >
      <DocEditor story={story} kind="beats" template={BEATS_TEMPLATE} height="460px" />
    </StageShell>
  );
}

// ═══════════════ 阶段 5：正文创作 ═══════════════

function DraftStage({ story, onOpenWriter }: { story: Story; onOpenWriter: () => void }) {
  const [chapters, setChapters] = useState<Chapter[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    void listChapters(story.id)
      .then((chs) => {
        if (!cancelled) setChapters(chs);
      })
      .catch(() => {
        if (!cancelled) setChapters([]);
      });
    return () => {
      cancelled = true;
    };
  }, [story.id]);

  return (
    <StageShell
      guide={
        <>
          <GuideTitle>正文规则（writing-and-revision）</GuideTitle>
          <GuideList items={[
            '锁定视角人物，不写其感知不到的信息',
            '每个剧情节点改变行动 / 信息 / 关系 / 情绪至少一项',
            '威胁带现实后果，证据本身就是反击',
            '每章保存后跑机械检查（编辑器右侧「体检」Tab）',
            '超字数时删环境、重复心理、解释性旁白，不删核心冲突',
          ]} />
        </>
      }
    >
      <div className="rounded-xl border border-stone-200/80 bg-white p-5">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-[13px] font-bold text-stone-800">章节进度</h3>
          <button onClick={onOpenWriter} className="brand-button inline-flex items-center gap-1.5 px-3.5 py-2 text-xs">
            <PenLine size={13} /> 打开写作页
          </button>
        </div>
        {chapters === null ? (
          <div className="py-10 flex items-center justify-center gap-2 text-[13px] text-stone-400">
            <Loader2 size={14} className="animate-spin" /> 加载章节…
          </div>
        ) : chapters.length === 0 ? (
          <div className="py-10 text-center text-[13px] text-stone-400">还没有章节，去写作页创建第一章</div>
        ) : (
          <ul className="divide-y divide-stone-50">
            {chapters.map((c) => {
              const words = (c.novel_content || '').replace(/<[^>]+>/g, '').replace(/\s/g, '').length;
              return (
                <li key={c.id} className="flex items-center gap-3 py-2.5 text-[12.5px]">
                  <span className="text-stone-300 font-display w-8">{c.chapter_number}</span>
                  <span className="flex-1 text-stone-700 truncate">{c.title || `第${c.chapter_number}章`}</span>
                  <span className="text-[11px] text-stone-400 tabular-nums">{words} 字</span>
                  <span className={`text-[10.5px] px-1.5 py-0.5 rounded-full ${words > 0 ? 'bg-emerald-50 text-emerald-600' : 'bg-stone-100 text-stone-400'}`}>
                    {words > 0 ? '已写' : '空章'}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        <p className="text-[11px] text-stone-400 mt-3 pt-3 border-t border-stone-100 leading-5">
          每章写完在写作页右侧「体检」跑机械检查（字数 / 感知密度 / AI 味模具句 / 视角），通过后再人工通读。
        </p>
      </div>
    </StageShell>
  );
}

// ═══════════════ 阶段 6：分层润色 ═══════════════

function ReviseStage({ story, onOpenApiKey }: { story: Story; onOpenApiKey: () => void }) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [chapterId, setChapterId] = useState<number | null>(null);
  const [checked, setChecked] = useState<string[]>(['immersive', 'deai', 'pace']);
  const [running, setRunning] = useState(false);
  const [revised, setRevised] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void listChapters(story.id).then((chs) => {
      if (cancelled) return;
      setChapters(chs);
      const lastWritten = [...chs].reverse().find((c) => (c.novel_content || '').trim());
      setChapterId(lastWritten?.id ?? chs[0]?.id ?? null);
    });
    return () => {
      cancelled = true;
    };
  }, [story.id]);

  const chapter = chapters.find((c) => c.id === chapterId) ?? null;
  const original = chapter ? (chapter.novel_content || '').replace(/<[^>]+>/g, '') : '';

  const run = useCallback(async () => {
    if (!chapter) return;
    setRunning(true);
    setRevised(null);
    try {
      const layers = REVISION_LAYERS.filter((l) => checked.includes(l.key)).map((l) => l.key);
      const res = await runLayeredRevision({ storyId: story.id, html: chapter.novel_content || '', layers });
      setRevised(res.html);
      toast.success('润色完成', { description: '对比原文与润色结果，确认后再应用' });
    } catch (err) {
      toast.error('润色失败', { description: err instanceof Error ? err.message : '未知错误' });
      if (err instanceof Error && /文本模型|api key/i.test(err.message)) onOpenApiKey();
    } finally {
      setRunning(false);
    }
  }, [chapter, checked, story.id, onOpenApiKey]);

  const apply = useCallback(async () => {
    if (!chapter || !revised) return;
    setApplying(true);
    try {
      await updateChapterContent(chapter.id, revised);
      toast.success('已应用到章节');
      setRevised(null);
    } catch (err) {
      toast.error('应用失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setApplying(false);
    }
  }, [chapter, revised]);

  return (
    <StageShell
      guide={
        <>
          <GuideTitle>分层润色（顺序不可变）</GuideTitle>
          <p className="text-[11px] text-stone-400 leading-5 mb-2">商业网文必须执行前三层；文学模式也做去 AI 味检查。</p>
          <GuideList items={REVISION_LAYERS.map((l) => `${l.label}：${l.desc}`)} />
          <p className="text-[11px] text-stone-400 leading-5 mt-3">
            润色不改变剧情事实：人物、事件、因果、章末事件原样保留，字数变化 ±10%。
          </p>
        </>
      }
    >
      <div className="rounded-xl border border-stone-200/80 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <select
            value={chapterId ?? ''}
            onChange={(e) => {
              setChapterId(Number(e.target.value));
              setRevised(null);
            }}
            className="h-9 rounded-lg border border-stone-200 bg-white px-3 text-[13px] text-stone-700 focus:outline-none focus:ring-2 focus:ring-emerald-200"
          >
            {chapters.map((c) => (
              <option key={c.id} value={c.id}>
                第{c.chapter_number}章 {c.title || ''}
              </option>
            ))}
          </select>
          <div className="flex flex-wrap gap-1.5">
            {REVISION_LAYERS.map((l) => (
              <button
                key={l.key}
                onClick={() =>
                  setChecked((prev) => (prev.includes(l.key) ? prev.filter((k) => k !== l.key) : [...prev, l.key]))
                }
                className={`px-2.5 py-1 rounded-full text-[11px] transition border ${
                  checked.includes(l.key)
                    ? 'bg-emerald-50 border-emerald-300 text-emerald-700 font-semibold'
                    : 'bg-white border-stone-200 text-stone-400'
                }`}
              >
                {l.label}
              </button>
            ))}
          </div>
          <button
            onClick={() => void run()}
            disabled={running || !chapter}
            className="brand-button inline-flex items-center gap-1.5 px-4 py-2 text-xs"
          >
            {running ? <Spinner size={12} /> : <Sparkles size={13} />}
            {running ? '润色中…' : `执行 ${checked.length} 层润色`}
          </button>
        </div>

        {!chapter && (
          <p className="text-[12px] text-stone-400 py-6 text-center">还没有章节，先去正文创作阶段写一章</p>
        )}

        {chapter && (running || revised) && (
          <div className="grid md:grid-cols-2 gap-4 animate-fade-in">
            <div>
              <div className="text-[11px] font-semibold text-stone-400 mb-1.5">原文（{original.length} 字）</div>
              <div className="rounded-lg border border-stone-100 bg-stone-50 p-3 max-h-[420px] overflow-y-auto text-[12px] leading-6 text-stone-600 whitespace-pre-wrap">
                {original}
              </div>
            </div>
            <div>
              <div className="text-[11px] font-semibold text-emerald-600 mb-1.5">润色后</div>
              {running ? (
                <div className="rounded-lg border border-emerald-100 bg-emerald-50/50 p-3 max-h-[420px] overflow-y-auto">
                  <div className="flex flex-col items-center justify-center h-40 gap-3">
                    <div className="relative w-8 h-8">
                      <div className="absolute inset-0 rounded-full border-2 border-emerald-100" />
                      <div className="absolute inset-0 rounded-full border-2 border-emerald-500 border-t-transparent animate-spin" />
                    </div>
                    <span className="text-[11.5px] text-emerald-700 animate-pulse">按层次顺序润色中…</span>
                  </div>
                </div>
              ) : (
                <>
                  <div className="rounded-lg border border-emerald-100 bg-white p-3 max-h-[420px] overflow-y-auto text-[12px] leading-6 text-stone-700 whitespace-pre-wrap">
                    {revised?.replace(/<[^>]+>/g, '')}
                  </div>
                  <button
                    onClick={() => void apply()}
                    disabled={applying}
                    className="brand-button inline-flex items-center gap-1.5 px-3.5 py-2 text-xs mt-2.5"
                  >
                    {applying ? <Spinner size={12} /> : <Check size={13} />}
                    {applying ? '应用中…' : '应用到章节'}
                  </button>
                </>
              )}
            </div>
          </div>
        )}

        {chapter && !running && !revised && (
          <p className="text-[12px] text-stone-400 leading-6 py-4">
            选择章节与润色层次后点击执行。前三层（代入感 / 去 AI 味 / 节奏）是商业网文必做层；润色结果先预览、确认无误后再应用到章节。
          </p>
        )}
      </div>
    </StageShell>
  );
}
