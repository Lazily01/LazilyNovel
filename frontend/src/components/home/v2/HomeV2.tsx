/**
 * 首页 v2 · 懒人写作连载工作台 (Panda Workbench v5 规范)
 * 双栏架构：
 * 左主栏：问候横幅 -> 连载正文断点卡片 (带严格 3 行摘录/上次写到这里/继续写) -> 灵感打字机开书 Dock (4帧眨眼小熊猫) -> 最近书架
 * 右副栏：副笔头像卡 -> 副笔便签随时记 (实时暂存/字数/交由副笔) -> 创作动态与任务卡 (正在跑的排最前 + 最近搞的 + 全部弹窗) -> 写之前瞄一眼 (最多3个 + 全部弹窗)
 * 适配有新书连载与新作者空白态两种模式，数据真实联通。
 */
import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronDown,
  History,
  Loader2,
  PenLine,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { fetchDashboardStats, type Story, type DashboardStats } from '../../../lib/api';
import { listChapters, type Chapter } from '../../../lib/api/chapters';
import { getGraphStatus, listForeshadowing, listTasks, type GraphStatus, type ForeshadowingItem } from '../../../lib/api/stories';
import { listGenerationJobs } from '../../../lib/api/generationJobs';
import { listStoryDrafts } from '../../../lib/api/storyDrafts';
import { getScriptOutline } from '../../../lib/api/scriptWriting';
import { GENRES, metaLabel } from '../../../storyMeta';
import { authStore } from '../../../lib/auth/authStore';
import { useStoryShelf } from '../../../hooks/useStoryShelf';
import type { InterviewBrief } from '../../../lib/plan/interviewBrief';
import { LS_KEYS, lsGetJSON, lsGetString } from '../../../lib/persist';
import type { SidebarKey } from '../../Sidebar';
import './home-v2.css';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenWorld?: (storyId: number, tab?: string) => void;
  onOpenGenWrite?: (params: {
    prompt: string;
    genre: string;
    audience: string;
    length: string;
    resumeDraft?: boolean;
  }) => void;
  /** 访谈收集完 → 打开一句话写书的规划弹窗（不先建书） */
  onPlanFromInterview?: (brief: InterviewBrief) => void;
}

const TYPING_LINES = [
  '世界陷入停电第七天，城市里只剩下广播电台还在响',
  '城市里最后一家书店要关门了，常客开始偷偷抄写禁书',
  '替人保管遗失记忆的快递员，收到一份写着自己名字的订单',
  '天文台确认那颗星正在离开，全镇为它办了一场告别演出',
  '高考前夜，全班突然收到一封写着自己未来的成绩单',
  'AI 法官第一次判决人类，被告席上站着的却是它的开发者',
  '老家拆迁前一天，我在祖宅墙缝里找到一封1987年的信',
  '她捡到一只会说话的猫，猫说能帮她找回失踪十年的哥哥',
  '孤儿院的孩子们每晚都会梦见同一座灯塔，灯塔在梦中呼唤他们',
  '她每天醒来都会忘记昨天，但日记里全是一个陌生人的笔迹',
];

const WIZARD_AUDIENCE: Record<string, string> = {
  '全频皆宜': '全频', '男频爽文': '男频', '女频情感': '女频',
};
const WIZARD_LENGTH: Record<string, string> = {
  '百万长篇': '长篇', '中篇小说 (10~30万字)': '中篇', '短篇故事 (3万字以内)': '短篇', '短剧': '短剧',
};

/* 开书 Dock 的胶囊选项：value 沿用原下拉框文案，保证 WIZARD_* 映射不变 */
const LENGTH_OPTIONS: { value: string; label: string; sub: string }[] = [
  { value: '短篇故事 (3万字以内)', label: '短篇', sub: '3万字内' },
  { value: '中篇小说 (10~30万字)', label: '中篇', sub: '10–30万' },
  { value: '百万长篇', label: '长篇', sub: '百万字' },
  { value: '短剧', label: '短剧', sub: '分集剧本' },
];
const AUDIENCE_OPTIONS = ['全频皆宜', '男频爽文', '女频情感'];
// 题材直接复用 storyMeta.GENRES（21 个），与开书向导 / 故事元数据同一套词，不再各自硬编码。
const GENRE_PRIMARY = ['玄幻', '都市', '科幻', '悬疑', '言情', '仙侠'];
const GENRE_MORE = GENRES.filter((g) => !GENRE_PRIMARY.includes(g));

interface ActivityItem {
  id: string;
  name: string;
  desc: string;
  time?: string;
  isRunning?: boolean;
  progress?: number;
  progressFillClass?: string;
  eta?: string;
  actionText?: string;
  onAction?: () => void;
}

type ActivityCategory = 'live' | 'wait' | 'done';

function activityCategory(activity: ActivityItem): ActivityCategory {
  if (activity.isRunning) return 'live';
  if (activity.actionText === '恢复' || activity.actionText === '去拍板') return 'wait';
  return 'done';
}

function stripHtml(html: string | null | undefined): string {
  if (!html) return '';
  return html.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
}

/** 提取断点处正文（最后停笔处的末尾段落，严格防长） */
function getBreakpointExcerpt(html: string | null | undefined): string {
  if (!html) return '';
  const plain = stripHtml(html);
  if (!plain) return '';
  // 按句号/换行取末尾停笔处的 2~3 句，唤醒记忆
  const sentences = plain.split(/(?<=[。！？\n])\s*/).filter(Boolean);
  if (sentences.length >= 2) {
    const tail = sentences.slice(-3).join('');
    return tail.length > 130 ? tail.slice(-130) : tail;
  }
  return plain.length > 120 ? plain.slice(-120) : plain;
}

function fmtTime(iso: string): string {
  try {
    const d = new Date(iso);
    const diff = Date.now() - d.getTime();
    const m = Math.floor(diff / 60000);
    if (m < 1) return '刚刚';
    if (m < 60) return `${m} 分钟前`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} 小时前`;
    return `${Math.floor(h / 24)} 天前`;
  } catch {
    return '';
  }
}

export default function HomeV2({ onSelectStory, onOpenApiKey, onNavigate, onOpenWorld, onOpenGenWrite, onPlanFromInterview }: Props) {
  const openBookWorld = (storyId?: number, tab?: string) => {
    if (storyId && onOpenWorld) onOpenWorld(storyId, tab);
    else onNavigate('world');
  };
  const shelf = useStoryShelf(onSelectStory, onPlanFromInterview);

  // 作品列表以服务端为准；空列表也是真实结果，不能回退到已删除作品的缓存。
  const stories = shelf.stories;
  const lastActiveStoryId = Number(lsGetString(LS_KEYS.currentStoryId));
  const latest =
    (lastActiveStoryId ? stories.find((s) => s.id === lastActiveStoryId) : null) ??
    stories[0] ??
    null;
  const otherStories = latest ? stories.filter((s) => s.id !== latest.id).slice(0, 3) : stories.slice(1, 4);

  // 仪表盘统计
  const [stats, setStats] = useState<DashboardStats | null>(null);

  // 连载主卡数据：章节列表与最新一章断点
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [factsState, setFactsState] = useState<'loading' | 'ready' | 'error'>('loading');
  // 记忆状态与伏笔数据
  const [memoryStatus, setMemoryStatus] = useState<GraphStatus | null>(null);
  const [foreshadowings, setForeshadowings] = useState<ForeshadowingItem[]>([]);

  // 灵感打字机状态
  const [ideaText, setIdeaText] = useState('');
  const [placeholderText, setPlaceholderText] = useState('▍');
  const [genre, setGenre] = useState(GENRE_PRIMARY[0]);
  const [audience, setAudience] = useState(AUDIENCE_OPTIONS[0]);
  const [length, setLength] = useState(LENGTH_OPTIONS[0].value);
  // 「更多」题材 popover
  const [genreMoreOpen, setGenreMoreOpen] = useState(false);
  const genreMoreRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!genreMoreOpen) return;
    const onDocDown = (e: MouseEvent) => {
      if (!genreMoreRef.current?.contains(e.target as Node)) setGenreMoreOpen(false);
    };
    document.addEventListener('mousedown', onDocDown);
    return () => document.removeEventListener('mousedown', onDocDown);
  }, [genreMoreOpen]);

  // 副笔随手记便签
  const [stickyText, setStickyText] = useState(() => {
    return lsGetString('lazily_custom_sticky_note') ?? '';
  });
  const [stickyStatus, setStickyStatus] = useState('仅存于本机');

  // 创作动态与任务（正在跑的在最前 + 最近搞的在后）
  const [activities, setActivities] = useState<ActivityItem[]>([]);

  // 弹窗状态：全部任务弹窗 / 全部伏笔弹窗
  const [showAllTasksModal, setShowAllTasksModal] = useState(false);
  const [showAllForeshadowingModal, setShowAllForeshadowingModal] = useState(false);
  const [activityFilter, setActivityFilter] = useState<ActivityCategory | 'all'>('all');

  // 1. 加载统计
  useEffect(() => {
    fetchDashboardStats()
      .then(setStats)
      .catch((err) => {
        console.warn('[HomeV2] 统计加载失败:', err);
      });
  }, []);

  // 切书时清空旧数据，忽略上一部作品迟到的响应。
  useEffect(() => {
    let active = true;
    setChapters([]);
    setMemoryStatus(null);
    setForeshadowings([]);
    setFactsState('loading');
    if (!latest) return () => { active = false; };
    listChapters(latest.id, { withContent: true })
      .then((items) => { if (active) setChapters(items); })
      .catch(() => { /* 无正文时展示中性空状态 */ });
    getGraphStatus(latest.id)
      .then((value) => { if (active) setMemoryStatus(value); })
      .catch(() => { /* 未检查不能显示已就绪 */ });
    listForeshadowing(latest.id)
      .then((result) => {
        if (!active) return;
        setForeshadowings(result.foreshadowing ?? []);
        setFactsState('ready');
      })
      .catch(() => { if (active) setFactsState('error'); });
    return () => { active = false; };
  }, [latest?.id]);

  // 3. 收集并排布「创作动态与任务」：正在跑的排在最前面，最近搞的紧随其后
  useEffect(() => {
    let active = true;

    const pollActivities = async () => {
      const running: ActivityItem[] = [];
      const historyItems: ActivityItem[] = [];

      // A. 图谱记忆分析中 (正在跑)
      if (latest) {
        try {
          const g = await getGraphStatus(latest.id);
          if (g.analyzing) {
            const total = latest.chapter_count ?? chapters.length ?? 0;
            const synced = g.synced_chapter_numbers?.length ?? 0;
            const pct = total > 0 ? Math.min(99, Math.round((synced / total) * 100)) : undefined;
            running.push({
              id: `graph-${latest.id}`,
              name: `《${latest.title}》记忆分析中`,
              desc: `已抽取第 ${synced}/${total} 章 · ${g.character_count} 角色 ${g.foreshadowing_count} 伏笔`,
              progress: pct,
              progressFillClass: 'green',
              isRunning: true,
              eta: '分析中',
              actionText: '记忆同步',
              onAction: () => openBookWorld(latest.id, 'analysis'),
            });
          }
        } catch {
          /* ignore */
        }
      }

      // B. 检查全书规划生成账本 (正在跑)
      try {
        const jobs = await listGenerationJobs(10);
        for (const job of jobs) {
          if (job.status === 'running') {
            running.push({
              id: `job-${job.id}`,
              name: `《${job.title || '全书规划'}》生成中`,
              desc: `懒懒推演中 · 已生成 ${job.chars.toLocaleString()} 字`,
              progressFillClass: 'brown',
              isRunning: true,
              eta: '推演中',
              actionText: '看进度',
              onAction: () => onOpenGenWrite?.({ prompt: '', genre: '', audience: '', length: '', resumeDraft: true }),
            });
          }
        }
      } catch {
        /* ignore */
      }

      // C. 检查短剧骨架 (正在跑)
      if (latest && latest.length_type === 'script') {
        try {
          const o = await getScriptOutline(latest.id);
          if (o.pending) {
            running.push({
              id: `script-${latest.id}`,
              name: `《${latest.title}》短剧骨架`,
              desc: `正在搭建分集剧情节奏点`,
              progress: o.progress ?? undefined,
              progressFillClass: 'green',
              isRunning: true,
              eta: '生成中',
              actionText: '查看',
              onAction: () => onSelectStory(latest),
            });
          }
        } catch {
          /* ignore */
        }
      }

      // C2. 检查服务端后台多章连写任务 (正在跑)
      try {
        if (typeof listTasks === 'function') {
          const bw = await listTasks('batch_write', 10);
          for (const task of bw?.tasks ?? []) {
            if (task.status !== 'pending' && task.status !== 'processing') continue;
            const meta = (task.metadata ?? {}) as {
              story_id?: number;
              title?: string;
              target_count?: number;
            };
            const detail = (task.progress_detail ?? {}) as {
              written_chapters?: unknown[];
              target_count?: number;
            };
            const writtenN = Array.isArray(detail.written_chapters) ? detail.written_chapters.length : 0;
            const totalN = detail.target_count ?? meta.target_count ?? 1;
            const targetStory = stories.find((s) => s.id === meta.story_id);
            running.push({
              id: `bw-${task.task_id}`,
              name: `《${meta.title || targetStory?.title || '新作'}》后台连写`,
              desc: `${task.message || '正在连写正文…'}（已完成 ${writtenN}/${totalN} 章）`,
              progress: task.progress > 0 ? task.progress : undefined,
              progressFillClass: 'green',
              isRunning: true,
              eta: '连写中',
              actionText: '去看正文',
              onAction: () => {
                if (targetStory) onSelectStory(targetStory);
                else onNavigate('write');
              },
            });
          }
        }
      } catch {
        /* ignore */
      }

      // D. 检查市场扫榜或向导草稿 (正在跑/待拍板)
      try {
        const marketDraft = lsGetJSON<{ title: string; status?: string }>(LS_KEYS.marketDraft);
        if (marketDraft && marketDraft.title) {
          running.push({
            id: 'market-draft',
            name: `《${marketDraft.title}》扫榜候选`,
            desc: '新书候选已生成，等待确认开书',
            isRunning: false,
            actionText: '去拍板',
            onAction: () => onNavigate('market'),
          });
        }
      } catch {
        /* ignore */
      }

      // E. 最近搞的：历史建书草稿与最近创作记录
      try {
        const drafts = await listStoryDrafts();
        for (const d of drafts.slice(0, 8)) {
          historyItems.push({
            id: `draft-${d.id}`,
            name: `《${d.title}》`,
            desc: `${d.kind === 'market_candidates' ? '市场扫榜' : '一句话灵感'} · ${d.status === 'created' ? '已建书' : '候选草稿'}`,
            time: fmtTime(d.updated_at),
            actionText: d.status === 'created' && d.story_id ? '去写作' : '恢复',
            onAction: () => {
              if (d.status === 'created' && d.story_id) {
                const target = stories.find((s) => s.id === d.story_id);
                if (target) onSelectStory(target);
                else onNavigate('write');
              } else if (d.kind === 'gen_wizard') {
                onOpenGenWrite?.({ prompt: '', genre: '', audience: '', length: '', resumeDraft: true });
              } else {
                onNavigate('market');
              }
            },
          });
        }
      } catch {
        /* ignore */
      }

      // F. 若历史还少，把当前最新连载的更新记录补充进去
      if (latest && historyItems.length < 2) {
        historyItems.push({
          id: `latest-${latest.id}`,
          name: `《${latest.title}》`,
          desc: `已记录 ${chapters.length} 章 · 最近编辑作品`,
          time: latest.last_updated ? fmtTime(latest.last_updated) : '今天',
          actionText: '继续写',
          onAction: () => onSelectStory(latest),
        });
      }

      // 正在跑的排在最前面，最近搞的紧随其后！
      const combined = [...running, ...historyItems];
      if (active) {
        setActivities(combined);
      }
    };

    void pollActivities();
    const interval = window.setInterval(pollActivities, 18_000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [latest?.id, chapters.length, onNavigate, onOpenGenWrite, onSelectStory, stories]);

  // 4. 灵感打字机动效
  useEffect(() => {
    let lineIdx = 0;
    let charIdx = 0;
    let timer: number | null = null;
    let active = true;

    const tick = () => {
      if (!active) return;
      if (ideaText) {
        setPlaceholderText('');
        return;
      }
      const cur = TYPING_LINES[lineIdx];
      charIdx++;
      setPlaceholderText(cur.slice(0, charIdx) + (charIdx < cur.length ? '▍' : ''));

      if (charIdx >= cur.length) {
        timer = window.setTimeout(() => {
          if (!active) return;
          lineIdx = (lineIdx + 1) % TYPING_LINES.length;
          charIdx = 0;
          timer = window.setTimeout(tick, 2600);
        }, 65);
      } else {
        timer = window.setTimeout(tick, 65);
      }
    };

    timer = window.setTimeout(tick, 400);

    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [ideaText]);

  // Tab 补全当前灵感
  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey && !e.nativeEvent.isComposing && !ideaText) {
      e.preventDefault();
      const clean = placeholderText.replace('▍', '');
      const matched = TYPING_LINES.find((line) => line.startsWith(clean)) || clean || TYPING_LINES[0];
      setIdeaText(matched);
    }
  };

  // 提交开书 / 构思
  const handleSubmitIdea = (e: React.FormEvent) => {
    e.preventDefault();
    const prompt = ideaText.trim() || placeholderText.replace('▍', '') || '一个出人意料的开篇故事';
    if (onOpenGenWrite) {
      onOpenGenWrite({
        prompt,
        genre,
        audience: WIZARD_AUDIENCE[audience] ?? audience,
        length: WIZARD_LENGTH[length] ?? length,
      });
    } else {
      shelf.openNew();
    }
  };

  // 小型便签同步保存，避免防抖尚未执行就刷新导致丢失。
  const saveSticky = (value: string) => {
    setStickyText(value);
    try {
      localStorage.setItem('lazily_custom_sticky_note', value);
      setStickyStatus('已保存到本机');
      return true;
    } catch {
      setStickyStatus('保存失败，请复制备份');
      return false;
    }
  };
  const handleStickyChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => saveSticky(e.target.value);
  const handleClearSticky = () => saveSticky('');
  const handleSyncToAssistant = () => {
    if (saveSticky(stickyText)) toast.success('便签已保存到本机', { description: '尚未同步到 AI 记忆。' });
    else toast.error('便签保存失败', { description: '内容仍保留在输入框，请先复制备份。', duration: Infinity });
  };

  // 计算最新一章断点正文（严格 3 行摘录）
  const lastChapter = chapters.length > 0 ? chapters[chapters.length - 1] : null;
  const currentChapterNum = lastChapter?.chapter_number ?? latest?.chapter_count ?? 1;
  const currentChapterTitle = lastChapter?.title || (latest?.chapter_count ? `最新草稿` : '开篇');
  const chapterExcerpt =
    getBreakpointExcerpt(lastChapter?.novel_content) ||
    latest?.description ||
    '暂无正文摘录，进入作品后继续写作。';

  const user = authStore.getState().user;
  const needKey = user !== null && !user?.has_active_text_endpoint;

  const todayWordCount = stats?.today_chars;
  const streakDays = stats?.streak_days;

  // 任务区仅展示前 2~3 项，超过在右上角点击「全部」查看
  const visibleActivities = activities.slice(0, 3);
  const taskSections = [
    { key: 'live' as const, title: '进行中', items: activities.filter((act) => activityCategory(act) === 'live') },
    { key: 'wait' as const, title: '待恢复', items: activities.filter((act) => activityCategory(act) === 'wait') },
    { key: 'done' as const, title: '已归档', items: activities.filter((act) => activityCategory(act) === 'done') },
  ];
  const filteredTaskSections = activityFilter === 'all'
    ? taskSections
    : taskSections.filter((section) => section.key === activityFilter);
  const filteredTaskCount = activityFilter === 'all'
    ? activities.length
    : taskSections.find((section) => section.key === activityFilter)?.items.length ?? 0;
  // 伏笔区仅展示前 3 项，超过在右上角点击「全部」查看
  const visibleForeshadowings = foreshadowings.slice(0, 3);

  // 若无本地缓存且初次加载中，展示书卷感微加载，避免闪现新作者空白态
  if (shelf.loading && stories.length === 0) {
    return (
      <div className="flex-1 min-w-0 flex items-center justify-center text-[var(--wb-ink-muted)] py-28">
        <div className="flex flex-col items-center gap-3 animate-pulse">
          <div className="w-12 h-12 rounded-2xl bg-[var(--wb-surface-warm)] flex items-center justify-center">
            <PenLine size={22} className="text-[var(--wb-brand-brown)]" />
          </div>
          <span className="text-xs text-[var(--wb-ink-muted)] tracking-wider font-serif">正在翻开你的创作空间…</span>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 min-w-0 flex flex-col overflow-y-auto">
      <main className="wb-main-stage">
        {needKey && (
          <div className="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-[var(--wb-accent-gold-soft)] border border-[var(--wb-border)] text-[var(--wb-brand-brown)] text-xs">
            <div className="flex items-center gap-2">
              <AlertTriangle size={15} className="shrink-0 text-[var(--wb-accent-gold)]" />
              <span>还没有配置模型 —— 懒懒续写、一致性检查和作品记忆整理都需要它。</span>
            </div>
            <button
              onClick={onOpenApiKey}
              className="px-3 py-1 rounded-md bg-[var(--wb-brand-brown)] text-[var(--c-brand-on)] font-medium hover:bg-[var(--wb-brand-brown-hover)] transition-colors"
            >
              去配置
            </button>
          </div>
        )}

        {/* 顶部状态带 */}
        <header className="wb-top-ribbon">
          <span className="wb-breadcrumb-tag">我的创作空间 / 工作台</span>
          {((todayWordCount ?? 0) > 0 || (streakDays ?? 0) > 0) && (
          <div className="wb-stats-group">
            <div className="wb-stat-pill">
              <span className="wb-stat-val">
                {todayWordCount?.toLocaleString() ?? '—'}
                {todayWordCount !== undefined && todayWordCount >= (stats?.daily_goal || 2000) && (
                  <span className="wb-stat-tag-done">今日全勤 ✓</span>
                )}
              </span>
              <span className="wb-stat-label">今日码字 (字)</span>
            </div>
            <div className="wb-stat-pill">
              <span className="wb-stat-val">{streakDays === undefined ? '—' : `${streakDays} 天`}</span>
              <span className="wb-stat-label">连续更新</span>
            </div>
          </div>
          )}
        </header>

        {/* 问候横幅 */}
        <section className="wb-welcome-banner">
          <div>
            <p className="wb-eyebrow">把故事，慢慢写下去</p>
            <h1>{latest ? '回来啦，接着上次写。' : '第一个故事，从一个念头开始。'}</h1>
            <p>{latest ? '故事停在这里，下一段交给你。' : '不必一开始就想好全部，先写下最想讲的那一幕。'}</p>
          </div>
        </section>

        {/* 双栏核心架构 */}
        <div className="wb-workspace-grid">
          {/* ── 左主栏：连载核心流 ── */}
          <section className="wb-main-column">
            {/* 连载主卡（仅在有书时渲染） */}
            {latest && (
              <article className="wb-current-story-card">
                <div className="wb-story-top">
                  <span className="wb-small-label">正在创作</span>
                  <span className="wb-saved-note">
                    <Check size={13} />
                    {latest.last_updated
                      ? `最近更新于 ${fmtTime(latest.last_updated)}`
                      : '暂无更新时间'}
                  </span>
                </div>

                <div className="wb-book-heading">
                  <h2>{latest.title}</h2>
                  <span>
                    {latest.genre || '长篇小说'} · {metaLabel('length_type', latest.length_type || 'long') || '小说'}
                  </span>
                </div>

                {/* 正文断点摘录（严格 3 行限制，取停笔断点处的末尾片段） */}
                <div className="wb-chapter-preview">
                  <p className="wb-chapter-number">
                    第 {currentChapterNum} {latest.length_type === 'script' ? '集' : '章'} · {currentChapterTitle}
                  </p>
                  <p className="wb-excerpt">{chapterExcerpt}</p>
                  <span className="wb-reading-mark">上次写到这里</span>
                </div>

                {/* 主操作按钮群 */}
                <div className="wb-story-actions">
                  <button className="wb-primary-btn" onClick={() => onSelectStory(latest)}>
                    {chapters.length > 0 ? `继续写第 ${currentChapterNum} 章` : '进入写作页'}
                    <ArrowRight size={15} />
                  </button>
                  <button
                    className="wb-btn-relax"
                    onClick={() => openBookWorld(latest.id)}
                  >
                    进入世界观
                  </button>
                  <button className="wb-text-btn" onClick={() => openBookWorld(latest.id, 'foreshadowing')}>
                    查看作品伏笔
                  </button>
                </div>

                <div className="wb-story-foot">
                  <span>
                    共 {latest.chapter_count ?? chapters.length} 章 · {(latest.total_words ?? 0).toLocaleString()} 字
                  </span>
                  <span>
                    {memoryStatus?.built
                      ? `已记住 ${memoryStatus.character_count} 位角色 · ${memoryStatus.foreshadowing_count} 条伏笔`
                      : '作品记忆尚未确认'}
                  </span>
                </div>
              </article>
            )}

            {/* 灵感速记与开书 Dock */}
            <article className="wb-idea-wrap">
              <div className="wb-create-heading">
                <label htmlFor="ideaInput">
                  {latest ? '留住一个新念头' : '开始你的第一部作品'}
                </label>
                <span>{latest ? '写一句话，让故事有个开头' : '写下一句话，懒懒陪你搭起整个世界'}</span>
              </div>

              <div className="wb-new-author-selectors">
                <div className="wb-chip-row">
                  <div className="wb-chip-block">
                    <span className="wb-chip-label">篇幅</span>
                    <div className="wb-chip-group" role="radiogroup" aria-label="篇幅">
                    {LENGTH_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        role="radio"
                        aria-checked={length === opt.value}
                        tabIndex={-1}
                        className="wb-chip"
                        onClick={() => setLength(opt.value)}
                      >
                        {opt.label}
                        <span className="wb-chip-sub">{opt.sub}</span>
                      </button>
                      ))}
                    </div>
                  </div>
                  <div className="wb-chip-block">
                    <span className="wb-chip-label">频道</span>
                    <div className="wb-chip-group" role="radiogroup" aria-label="频道">
                      {AUDIENCE_OPTIONS.map((option) => (
                      <button
                        key={option}
                        type="button"
                        role="radio"
                        aria-checked={audience === option}
                        tabIndex={-1}
                        className="wb-chip"
                          onClick={() => setAudience(option)}
                        >
                          {option}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="wb-chip-row">
                  <span className="wb-chip-label">题材</span>
                  <div className="wb-chip-group" role="radiogroup" aria-label="题材">
                    {GENRE_PRIMARY.map((option) => (
                      <button
                        key={option}
                        type="button"
                        role="radio"
                        aria-checked={genre === option}
                        tabIndex={-1}
                        className="wb-chip"
                        onClick={() => setGenre(option)}
                      >
                        {option}
                      </button>
                    ))}
                    <div className={`wb-chip-more ${genreMoreOpen ? 'open' : ''}`} ref={genreMoreRef}>
                      <button
                        type="button"
                        className="wb-chip"
                        aria-haspopup="true"
                        aria-expanded={genreMoreOpen}
                        data-active={GENRE_MORE.includes(genre) ? 'true' : undefined}
                        tabIndex={-1}
                        onClick={() => setGenreMoreOpen((open) => !open)}
                      >
                        {GENRE_MORE.includes(genre) ? genre : '更多'}
                        <ChevronDown size={10} strokeWidth={2.4} />
                      </button>
                      {genreMoreOpen && (
                        <div className="wb-chip-popover" role="menu" aria-label="其他题材">
                          <span className="wb-chip-popover-title">更多题材 · {GENRES.length} 个</span>
                          {GENRE_MORE.map((option) => (
                            <button
                              key={option}
                              type="button"
                              role="menuitemradio"
                              aria-checked={genre === option}
                              className="wb-chip"
                              onClick={() => {
                                setGenre(option);
                                setGenreMoreOpen(false);
                              }}
                            >
                              {option}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              <form className="wb-idea-row-box" onSubmit={handleSubmitIdea}>
                <div className="wb-panda-blink-slot" title="小熊猫懒懒待命中">
                  <div className="wb-panda-blink-sprite" />
                </div>
                <input
                  id="ideaInput"
                  type="text"
                  className="wb-idea-input"
                  value={ideaText}
                  onChange={(e) => setIdeaText(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder={placeholderText}
                />
                <button type="submit" className="wb-idea-submit-btn">
                  <span>{latest ? '开始构思' : '生成作品大纲并开书'}</span>
                  <ArrowRight size={14} />
                </button>
              </form>

              <div className="wb-idea-foot-row">
                <div className="wb-chips-tray">
                  <span className="wb-chips-label">还没想法？试试这些：</span>
                  <button
                    type="button"
                    className="wb-idea-chip"
                    onClick={() => setIdeaText('高考前夜，全班突然收到一封写着自己未来的成绩单')}
                  >
                    高考前夜成绩单
                  </button>
                  <button
                    type="button"
                    className="wb-idea-chip"
                    onClick={() => setIdeaText('替人保管遗失记忆的快递员，收到一份写着自己名字的订单')}
                  >
                    记忆快递员
                  </button>
                  <button
                    type="button"
                    className="wb-idea-chip"
                    onClick={() => setIdeaText('世界陷入停电第七天，城市里只剩下广播电台还在响')}
                  >
                    停电电台
                  </button>
                  <button
                    type="button"
                    className="wb-idea-chip"
                    onClick={() => setIdeaText('城市里最后一家书店要关门了，常客开始偷偷抄写禁书')}
                  >
                    禁书店
                  </button>
                </div>
                <button
                  type="button"
                  className="wb-idea-chip shrink-0"
                  onClick={() => shelf.openNew()}
                >
                  想从零手写？直接建空白书 →
                </button>
              </div>
            </article>

            {/* 最近作品书架（有其他作品时展示） */}
            {otherStories.length > 0 && (
              <article className="wb-recent-wrap">
                <div className="wb-section-title">
                  <h2>最近动过的笔</h2>
                  <button
                    className="wb-text-btn"
                    style={{ padding: '4px 10px', fontSize: '11px' }}
                    onClick={() => shelf.openNew()}
                  >
                    新建其他作品
                  </button>
                </div>

                <div className="wb-manuscripts-list">
                  {otherStories.map((story) => (
                    <div
                      key={story.id}
                      className="wb-manuscript-item"
                      onClick={() => onSelectStory(story)}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="wb-mini-book-badge">
                          {story.title.slice(0, 1)}
                        </div>
                        <div className="wb-book-desc-group min-w-0">
                          <h3 className="truncate">{story.title}</h3>
                          <p>
                            {story.genre || '故事'} · {story.chapter_count ?? 0} {story.length_type === 'script' ? '集' : '章'} ·{' '}
                            {((story.total_words ?? 0) / 10000).toFixed(1)} 万字
                          </p>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            openBookWorld(story.id);
                          }}
                          className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2 py-1 text-[11px] font-medium text-[var(--c-text-soft)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                        >
                          世界观
                        </button>
                        <span className="text-[11px] text-[var(--wb-brand-brown)] font-medium">
                          继续写 →
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </article>
            )}
          </section>

          {/* ── 右副栏：副笔与后台任务感知中心 ── */}
          <aside className="wb-notes-column">
            {/* 1. 副笔身份头像卡 + 随手记便签 */}
            <article className="wb-panda-companion-header">
              <div className="wb-panda-stage">
                <div className="wb-panda-avatar-box">
                  <div className="wb-panda-blink-sprite lg" />
                </div>
                <div>
                  <span className="wb-small-label">你的写作伙伴</span>
                  <h2>懒懒在这儿</h2>
                  <p>陪你接着写</p>
                </div>
              </div>

              {/* 副笔随手记便签 */}
              <div className="wb-companion-sticky-note">
                <div className="wb-sticky-top-bar">
                  <span className="wb-sticky-tag-title">
                    <PenLine size={12} />
                    懒懒便签 · 随手记
                  </span>
                  <span className="wb-sticky-status">{stickyStatus}</span>
                </div>
                <textarea
                  className="wb-sticky-textarea"
                  rows={3}
                  value={stickyText}
                  onChange={handleStickyChange}
                  placeholder="随手记下剧情碎片、人设要点、下章台词…"
                />
                <div className="wb-sticky-bottom-bar">
                  <span className="wb-sticky-char-count">{stickyText.length} 字</span>
                  <div className="wb-sticky-action-group">
                    <button type="button" className="wb-sticky-btn" onClick={handleClearSticky}>
                      清空
                    </button>
                    <button
                      type="button"
                      className="wb-sticky-btn primary"
                      onClick={handleSyncToAssistant}
                    >
                      保存到本机
                    </button>
                  </div>
                </div>
              </div>
            </article>

            {/* 2. 创作动态与任务卡 (正在跑的排在最前 + 最近搞的在后，拒绝生硬假状态) */}
            <article className="wb-side-task-card">
              <div className="wb-side-task-header">
                <div className="wb-side-task-title-wrap">
                  {activities.some((a) => a.isRunning) ? (
                    <span className="wb-pulse-indicator" />
                  ) : (
                    <History size={14} className="text-[var(--wb-brand-brown)]" />
                  )}
                  <span className="wb-side-task-title">创作动态与任务</span>
                </div>
                {activities.length > 3 && (
                  <button
                    type="button"
                    className="wb-view-all-btn"
                    onClick={() => {
                      setActivityFilter('all');
                      setShowAllTasksModal(true);
                    }}
                  >
                    全部 ({activities.length}) →
                  </button>
                )}
              </div>

              {visibleActivities.length > 0 ? (
                <div className="wb-side-task-list">
                  {visibleActivities.map((act) => (
                    <div key={act.id} className="wb-side-task-item">
                      <div className="wb-side-task-item-head">
                        <span className="wb-side-task-name" title={act.name}>
                          {act.name}
                        </span>
                        {typeof act.progress === 'number' ? (
                          <span className="wb-side-task-pct">{act.progress}%</span>
                        ) : act.time ? (
                          <span className="text-[11px] text-[var(--wb-ink-muted)]">{act.time}</span>
                        ) : null}
                      </div>
                      <p className="wb-side-task-desc">{act.desc}</p>
                      {typeof act.progress === 'number' && (
                        <div className="wb-side-progress-bar">
                          <div
                            className={`wb-side-progress-fill ${act.progressFillClass || 'green'}`}
                            style={{ width: `${act.progress}%` }}
                          />
                        </div>
                      )}
                      <div className="wb-side-task-action-row">
                        <span className="wb-side-task-eta">{act.eta || (act.isRunning ? '进行中' : '已记录')}</span>
                        {act.actionText && (
                          <button
                            type="button"
                            className="wb-side-action-btn"
                            onClick={act.onAction}
                          >
                            {act.actionText}
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="py-3 text-center text-xs text-[var(--wb-ink-secondary)]">
                  暂无任务，开启创作后懒懒将在此实时记录动态。
                </div>
              )}
            </article>

            {/* 3. 写之前，瞄一眼 (最多展示 3 项，超过显示「全部」入口) */}
            <article className="wb-pre-write-notes">
              <div className="wb-notes-header">
                <h2>写之前，瞄一眼</h2>
                {foreshadowings.length > 3 ? (
                  <button
                    type="button"
                    className="wb-view-all-btn"
                    onClick={() => setShowAllForeshadowingModal(true)}
                  >
                    全部 ({foreshadowings.length}) →
                  </button>
                ) : (
                  <span className="wb-notes-count-tag">
                    {latest ? `${foreshadowings.length} 项` : '待开启'}
                  </span>
                )}
              </div>

              {latest ? (
                <div>
                  {visibleForeshadowings.length > 0 ? (
                    visibleForeshadowings.map((f) => (
                      <div key={f.uuid} className="wb-note-card">
                        <span className="wb-note-tag">
                          伏笔提醒 · {({ pending: '待回收', paid_off: '已回收', resolved: '已回收', dropped: '已放弃', planted: '已埋设', hinted: '待回收' }[f.latest_status] ?? '待确认')}
                        </span>
                        <h3>{f.name}</h3>
                        <p>{f.summary}</p>
                        <button
                          type="button"
                          className="wb-note-link-btn"
                          onClick={() => openBookWorld(latest.id, 'foreshadowing')}
                        >
                          查看世界观
                          <ArrowRight size={12} />
                        </button>
                      </div>
                    ))
                  ) : (
                    <p className="wb-empty-notes-notice">
                      {factsState === 'loading' ? '正在读取伏笔记录…' : factsState === 'error' ? '伏笔加载失败，请进入世界观重试。' : '暂无伏笔记录，分析章节后会显示在这里。'}
                    </p>
                  )}
                </div>
              ) : (
                <div className="wb-empty-notes-notice">
                  <p>
                    第一部作品开始创作后，全书伏笔跟踪、剧情节拍提醒与角色状态断言都会收录在这里，随时提醒你不崩人设、不漏伏笔。
                  </p>
                </div>
              )}
            </article>

            <div className="wb-quiet-footer-note">
              {latest ? '不急，写好眼前这一段。' : '不急，故事总有开头。'}
            </div>
          </aside>
        </div>
      </main>

      {/* 弹窗：全部创作动态与任务 */}
      {showAllTasksModal && (
        <div
          className="wb-modal-backdrop"
          onClick={() => setShowAllTasksModal(false)}
        >
          <div
            className="wb-modal-panel wb-task-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="wb-task-modal-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="wb-task-modal-head">
              <div className="wb-task-head-icon">
                <History size={19} />
              </div>
              <div className="wb-task-head-copy">
                <div className="wb-task-head-title">
                  <span id="wb-task-modal-title">创作动态与任务</span>
                  <span className="wb-modal-badge">{activities.length} 项记录</span>
                </div>
                <p>灵感草稿、建书任务与写作进度，都收在这一册里。</p>
              </div>
              <button
                className="wb-modal-close"
                onClick={() => setShowAllTasksModal(false)}
                aria-label="关闭"
              >
                <X size={16} />
              </button>
            </div>

            <div className="wb-task-summary" aria-label="任务分类">
              {taskSections.map((section) => (
                <button
                  key={section.key}
                  type="button"
                  className={`wb-task-summary-item ${section.key} ${activityFilter === section.key ? 'active' : ''}`}
                  aria-pressed={activityFilter === section.key}
                  onClick={() => setActivityFilter((current) => current === section.key ? 'all' : section.key)}
                >
                  <span className="wb-task-summary-dot" />
                  <span className="wb-task-summary-copy">
                    <span>{section.title}</span>
                    <b>{section.items.length}</b>
                  </span>
                </button>
              ))}
            </div>

            <div className="wb-task-modal-body">
              {filteredTaskSections.map((section) => section.items.length > 0 && (
                <section key={section.key} className="wb-task-section">
                  <div className="wb-task-section-title"><span>{section.title}</span></div>
                  <div className="wb-task-list">
                    {section.items.map((act) => {
                      const category = activityCategory(act);
                      const categoryLabel = category === 'live' ? '进行中' : category === 'wait' ? '待恢复' : '已归档';
                      return (
                        <article key={act.id} className={`wb-task-activity ${category}`}>
                          <span className="wb-task-status-mark" aria-hidden="true">
                            {category === 'live' ? <Loader2 size={14} className="animate-spin" /> : category === 'wait' ? <PenLine size={14} /> : <Check size={14} />}
                          </span>
                          <div className="wb-task-activity-main">
                            <div className="wb-task-activity-head">
                              <span className="wb-task-activity-title">{act.name}</span>
                              {(act.time || act.eta) && <span className="wb-task-activity-time">{act.time || act.eta}</span>}
                            </div>
                            <p className="wb-task-activity-desc">{act.desc}</p>
                            {typeof act.progress === 'number' && (
                              <div className="wb-task-progress">
                                <div className="wb-task-progress-track">
                                  <div
                                    className={`wb-task-progress-fill ${act.progressFillClass || 'green'}`}
                                    style={{ width: `${act.progress}%` }}
                                  />
                                </div>
                                <span className="wb-task-progress-value">{act.progress}%</span>
                              </div>
                            )}
                            <div className="wb-task-activity-foot">
                              <span className={`wb-task-tag ${category}`}>{categoryLabel}</span>
                              {act.eta && act.time && <span className="wb-task-eta">{act.eta}</span>}
                            </div>
                          </div>
                          {act.actionText && (
                            <button
                              type="button"
                              className={`wb-task-action ${category === 'live' ? 'primary' : ''}`}
                              onClick={() => {
                                setShowAllTasksModal(false);
                                act.onAction?.();
                              }}
                            >
                              {act.actionText}
                            </button>
                          )}
                        </article>
                      );
                    })}
                  </div>
                </section>
              ))}
              {filteredTaskCount === 0 && (
                <div className="wb-task-empty">当前分类还没有记录。</div>
              )}
            </div>

            <div className="wb-task-modal-foot">
              <span>{activityFilter === 'all' ? `显示全部 ${filteredTaskCount} 项` : `显示${taskSections.find((section) => section.key === activityFilter)?.title} ${filteredTaskCount} 项`}</span>
              <span>点击上方分类筛选</span>
            </div>
          </div>
        </div>
      )}

      {/* 弹窗：写之前瞄一眼 · 全部伏笔与提醒 */}
      {showAllForeshadowingModal && (
        <div
          className="wb-modal-backdrop"
          onClick={() => setShowAllForeshadowingModal(false)}
        >
          <div className="wb-modal-panel" onClick={(e) => e.stopPropagation()}>
            <div className="wb-modal-head">
              <div className="wb-modal-title">
                <span>写之前，瞄一眼 · 全部伏笔</span>
                <span className="wb-modal-badge">{foreshadowings.length} 项</span>
              </div>
              <button
                className="wb-modal-close"
                onClick={() => setShowAllForeshadowingModal(false)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="wb-modal-body">
              {foreshadowings.map((f) => (
                <div key={f.uuid} className="wb-note-card">
                  <span className="wb-note-tag">
                    伏笔提醒 · {({ pending: '待回收', paid_off: '已回收', resolved: '已回收', dropped: '已放弃', planted: '已埋设', hinted: '待回收' }[f.latest_status] ?? '待确认')}
                  </span>
                  <h3>{f.name}</h3>
                  <p style={{ WebkitLineClamp: 'unset' }}>{f.summary}</p>
                  <button
                    type="button"
                    className="wb-note-link-btn"
                    onClick={() => {
                      setShowAllForeshadowingModal(false);
                      openBookWorld(latest?.id, 'foreshadowing');
                    }}
                  >
                    前往世界观查看完整证据链
                    <ArrowRight size={12} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* 复用全局建书与导入弹窗 */}
      {shelf.dialogs}
    </div>
  );
}
