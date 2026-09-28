/**
 * 首页 v2 · 创作动态（单卡 + 查看全部弹窗）
 * 2026-09-07 合并 TaskTray（任务轮询）+ HistoryBuild（历史建书）：
 * 默认卡片只露前 3 条，「查看全部」弹窗展示完整列表（含来源筛选）。
 * 任务进行中展示进度；同步完成后不再保留完成记录（不长期占位）。
 */
import { useEffect, useRef, useState } from 'react';
import { BarChart3, BookOpenCheck, BrainCircuit, History as HistoryIcon, X } from 'lucide-react';
import { toast } from 'sonner';
import type { Story } from '../../../lib/api';
import { getStory, listStoryDrafts, type StoryDraftItem, type StoryDraftKind } from '../../../lib/api';
import { getGraphStatus } from '../../../lib/api/stories';
import { getScriptOutline } from '../../../lib/api/scriptWriting';
import { listGenerationJobs } from '../../../lib/api/generationJobs';
import { LS_KEYS, lsGetJSON, lsRemove } from '../../../lib/persist';
import type { SidebarKey } from '../../Sidebar';
import { Reveal } from './fx';

interface TaskItem {
  id: string;
  icon: React.ReactNode;
  label: React.ReactNode;
  /** 进度 0-100；有值显示进度条+百分比 */
  progress?: number;
  /** 进度说明（如 第 12/30 章） */
  progressNote?: string;
  /** 行动入口（看进度/重试）——没有则该行纯展示不可点 */
  action?: { text: string; onClick: () => void };
}

/** 弹窗用的统一行：任务/建书 */
interface Row {
  key: string;
  icon: React.ReactNode;
  label: React.ReactNode;
  progress?: number;
  progressNote?: string;
  time?: string;
  tag?: { text: string; done?: boolean };
  action?: { text: string; onClick: () => void };
  spinner?: boolean;
}

interface Props {
  stories: Story[];
  /** 外部刷新信号（写完章/导航回来时触发立即重查） */
  refreshKey?: number;
  onOpenMarket?: () => void;
  onOpenGenWrite?: () => void;
  onOpenStory: (story: Story) => void;
  onNavigate: (key: SidebarKey) => void;
}

const POLL_MS = 30_000;

const KINDS: Array<{ key: '' | StoryDraftKind; label: string }> = [
  { key: '', label: '全部' },
  { key: 'market_candidates', label: '市场扫榜' },
  { key: 'gen_wizard', label: '一句话' },
];

/* ── 历史建书：快照存档 → 已建书直达 / 待建书恢复 ── */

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

export default function Feed({
  stories,
  refreshKey = 0,
  onOpenMarket,
  onOpenGenWrite,
  onOpenStory,
  onNavigate,
}: Props) {
  const storyPollKey = stories
    .map((story) => `${story.id}:${story.chapter_count ?? 0}:${story.length_type ?? ''}`)
    .join('|');
  const storiesRef = useRef(stories);
  storiesRef.current = stories;
  /* 任务区状态 */
  const [tasks, setTasks] = useState<TaskItem[] | null>(null);

  /* 历史建书区状态 */
  const [items, setItems] = useState<StoryDraftItem[] | null>(null);
  const [kind, setKind] = useState<'' | StoryDraftKind>('');

  /* 查看全部弹窗 */
  const [open, setOpen] = useState(false);

  /* 清理旧的完成记录（已废弃该功能，不再展示） */
  useEffect(() => {
    lsRemove(LS_KEYS.taskDone);
  }, []);

  useEffect(() => {
    let active = true;
    let generation = 0;
    // 首次进入首页时发现正在运行的任务；之后只轮询这些任务。
    // 旧实现每 30 秒扫描全部作品，即使所有分析都已结束也永不停止。
    let analyzingStoryIds = new Set<number>();
    let pendingScriptIds = new Set<number>();

    const collect = async (discover = false) => {
      const currentGeneration = ++generation;
      const collected: TaskItem[] = [];
      const currentStories = storiesRef.current;
      // 1) 图谱记忆抽取中（分析引擎 running；进度 = 已同步章 / 总章）
      const graphStories = discover
        ? currentStories
        : currentStories.filter((story) => analyzingStoryIds.has(story.id));
      const nextAnalyzingStoryIds = new Set<number>();
      await Promise.all(
        graphStories.map(async (s) => {
          try {
            const g = await getGraphStatus(s.id);
            if (g.analyzing) {
              nextAnalyzingStoryIds.add(s.id);
              const total = s.chapter_count ?? 0;
              const synced = g.synced_chapter_numbers?.length ?? 0;
              const pct = total > 0 ? Math.min(99, Math.round((synced / total) * 100)) : 0;
              collected.push({
                id: `graph-${s.id}`,
                icon: <BrainCircuit size={14} className="text-emerald-600" />,
                label: <>《{s.title}》记忆分析中（已抽取 {g.character_count} 角色 · {g.foreshadowing_count} 伏笔）</>,
                progress: pct,
                progressNote: total > 0 ? `第 ${synced}/${total} 章` : undefined,
              });
            }
          } catch { /* 状态拉取失败不阻塞 */ }
        }),
      );
      analyzingStoryIds = nextAnalyzingStoryIds;
      // 2) 短剧骨架生成中（大纲 pending，后端 progress 落库）
      const scriptStories = discover
        ? currentStories.filter((s) => s.length_type === 'script')
        : currentStories.filter((s) => pendingScriptIds.has(s.id));
      const nextPendingScriptIds = new Set<number>();
      await Promise.all(
        scriptStories.map(async (s) => {
            try {
              const o = await getScriptOutline(s.id);
              if (o.pending && o.failed) {
                // 服务重启杀掉骨架后台任务后（启动回收器标记 failed），如实显示失败，
                // 不再放进轮询名单——「生成中」挂几天比失败更吓人
                collected.push({
                  id: `script-${s.id}`,
                  icon: <BookOpenCheck size={14} className="text-red-500" />,
                  label: <>《{s.title}》短剧骨架生成失败{o.error ? `：${o.error}` : ''}</>,
                  action: onOpenGenWrite ? { text: '去重试', onClick: () => onOpenGenWrite() } : undefined,
                });
              } else if (o.pending) {
                nextPendingScriptIds.add(s.id);
                collected.push({
                  id: `script-${s.id}`,
                  icon: <BookOpenCheck size={14} className="text-amber-600" />,
                  label: <>《{s.title}》短剧骨架生成中</>,
                  progress: o.progress ?? 0,
                });
              }
            } catch { /* 无大纲的短剧（未生成）不视为进行中 */ }
          }),
      );
      pendingScriptIds = nextPendingScriptIds;
      // 3) 市场草稿（拆解中 / 拆解完待拍板 / 候选已生成待建书）
      try {
        const d = lsGetJSON<{ status?: string; title: string; dissection?: unknown; candidates?: unknown }>(LS_KEYS.marketDraft);
        if (d) {
          const candidatesDone = d.status === 'candidates' && !!d.candidates;
          const running = d.status === 'running' || (!d.dissection && !candidatesDone);
          collected.push({
            id: 'market-draft',
            icon: <BarChart3 size={14} style={{ color: 'var(--c-brand-brown, #8a5a32)' }} />,
            label: (
              <>
                {candidatesDone
                  ? <>《{d.title}》新书候选已生成，还没建书</>
                  : running
                    ? <>《{d.title}》拆解中/中断，还没完成</>
                    : <>《{d.title}》拆解完成，还没拍板</>}
              </>
            ),
          });
        }
      } catch { /* 忽略损坏草稿 */ }
      // 4) 建书向导草稿（规划已生成未确认）
      try {
        const raw = localStorage.getItem(LS_KEYS.genWizardDraft);
        if (raw) {
          const d = JSON.parse(raw) as {
            outline?: { title?: string };
            scriptOutline?: { source?: string };
          };
          const title = d.outline?.title || d.scriptOutline?.source;
          if (title) {
            collected.push({
              id: 'wizard-draft',
              icon: <BookOpenCheck size={14} style={{ color: 'var(--c-brand-brown, #8a5a32)' }} />,
              label: <>《{title}》规划已生成，还没确认</>,
            });
          }
        }
      } catch { /* 忽略损坏草稿 */ }
      // 5) 生成任务账本（后端 SSE 落账）：进行中的规划 + 24h 内失败的（花钱的任务不能失联）
      try {
        const jobs = await listGenerationJobs(20);
        const dayAgo = Date.now() - 24 * 3600 * 1000;
        for (const job of jobs) {
          if (job.status === 'running') {
            collected.push({
              id: `genjob-${job.id}`,
              icon: <BookOpenCheck size={14} className="text-emerald-600" />,
              label: <>《{job.title || '未命名'}》全书规划生成中（已 {job.chars} 字）</>,
              action: onOpenGenWrite ? { text: '看进度', onClick: () => onOpenGenWrite() } : undefined,
            });
          } else if (job.status === 'failed' && new Date(job.created_at).getTime() > dayAgo) {
            collected.push({
              id: `genjob-${job.id}`,
              icon: <BookOpenCheck size={14} className="text-red-500" />,
              label: <>《{job.title || '未命名'}》规划生成失败{job.error ? `：${job.error}` : ''}</>,
              // 重试 = 带着草稿里的原配置重开向导（不自动烧钱，生成仍需用户点）
              action: onOpenGenWrite ? { text: '去重试', onClick: () => onOpenGenWrite() } : undefined,
            });
          }
        }
      } catch { /* 任务账本拉取失败不阻塞 */ }
      if (active && currentGeneration === generation) setTasks(collected);
    };

    void collect(true);
    const timer = window.setInterval(() => active && void collect(false), POLL_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [storyPollKey, refreshKey]);

  useEffect(() => {
    let active = true;
    listStoryDrafts()
      .then((nextItems) => { if (active) setItems(nextItems); })
      .catch(() => { if (active) setItems([]); });
    return () => { active = false; };
  }, []);

  /* 历史区可见行（来源于筛选） */
  const historyAll = items ?? [];
  const historyFiltered = kind ? historyAll.filter((i) => i.kind === kind) : historyAll;

  const goStory = async (id: number) => {
    try {
      const story = await getStory(id);
      onOpenStory(story);
    } catch {
      toast.error('作品不存在或已删除');
    }
  };

  const historyRow = (d: StoryDraftItem): Row => ({
    key: `draft-${d.id}`,
    icon: (
      <BookOpenCheck
        size={13}
        style={d.kind === 'market_candidates' ? { color: 'var(--c-brand-brown, #8a5a32)' } : { color: 'var(--c-brand-hover)' }}
      />
    ),
    label: <>《{d.title}》</>,
    tag: {
      text: `${d.kind === 'market_candidates' ? '扫榜' : '一句话'} · ${d.status === 'created' ? '已建书' : '待建书'}`,
      done: d.status === 'created',
    },
    time: fmtTime(d.updated_at),
    action:
      d.status === 'created' && d.story_id
        ? { text: '去写作', onClick: () => void goStory(d.story_id!) }
        : d.kind === 'gen_wizard'
          ? { text: '打开向导', onClick: onOpenGenWrite ?? (() => {}) }
          : { text: '恢复候选', onClick: () => onNavigate('market') },
  });

  /* 任务区行：进行中带进度；草稿类带恢复入口 */
  const taskRow = (t: TaskItem): Row => ({
    key: t.id,
    icon: t.icon,
    label: t.label,
    progress: t.progress,
    progressNote: t.progressNote,
    spinner: t.progress === undefined,
    action:
      t.action ??
      (t.id === 'market-draft'
        ? { text: onOpenMarket ? '去处理' : '', onClick: onOpenMarket ?? (() => {}) }
        : t.id === 'wizard-draft'
          ? { text: onOpenGenWrite ? '继续' : '', onClick: onOpenGenWrite ?? (() => {}) }
          : undefined),
  });

  /* 进行中任务 > 历史建书 */
  const allRows: Row[] = [...(tasks ?? []).map(taskRow), ...historyFiltered.map(historyRow)];
  const visibleRows = allRows.slice(0, 3);
  const total = (tasks?.length ?? 0) + historyAll.length;

  if (!tasks || total === 0) return null;

  const rowEl = (r: Row) => (
    <div key={r.key} className="hv2-feed-row">
      {r.icon}
      <span className="hv2-feed-lbl">{r.label}</span>
      {typeof r.progress === 'number' ? (
        <>
          <span className="hv2-feed-bar"><i style={{ width: `${Math.max(4, r.progress)}%` }} /></span>
          <span className="hv2-feed-pct">{r.progress}%</span>
          {r.progressNote && <span className="hv2-feed-note">{r.progressNote}</span>}
        </>
      ) : r.spinner ? (
        <span className="hv2-feed-spin" aria-label="进行中" />
      ) : null}
      {r.tag && <span className={`hv2-feed-tag ${r.tag.done ? 'done' : ''}`}>{r.tag.text}</span>}
      {r.time && <span className="hv2-feed-time">{r.time}</span>}
      {r.action?.text && (
        <button className="hv2-feed-act" onClick={r.action.onClick}>
          {r.action.text}
        </button>
      )}
    </div>
  );

  return (
    <Reveal delay={30}>
      <section className="hv2-feed" aria-label="创作动态">
        <div className="hv2-feed-head">
          <span className="hv2-feed-title">
            <HistoryIcon size={14} /> 创作动态
          </span>
          {total > visibleRows.length && (
            <button className="hv2-feed-all" onClick={() => setOpen(true)}>
              查看全部({total})
            </button>
          )}
        </div>
        <div className="hv2-feed-body">{visibleRows.map(rowEl)}</div>
      </section>

      {open && (
        <div className="hv2-feed-modal" role="dialog" aria-modal="true" aria-label="全部创作动态" onClick={() => setOpen(false)}>
          <div className="hv2-feed-panel" onClick={(e) => e.stopPropagation()}>
            <div className="hv2-feed-mhead">
              <span className="hv2-feed-title">
                <HistoryIcon size={14} /> 创作动态
              </span>
              <div className="hv2-feed-chips">
                {KINDS.map((k) => (
                  <span
                    key={k.key || 'all'}
                    className={`hv2-feed-chip${kind === k.key ? ' on' : ''}`}
                    onClick={() => setKind(k.key)}
                  >
                    {k.label}
                  </span>
                ))}
              </div>
              <button className="hv2-feed-x" aria-label="关闭" onClick={() => setOpen(false)}>
                <X size={15} />
              </button>
            </div>
            <div className="hv2-feed-body">
              {allRows.length > 0 ? allRows.map(rowEl) : <div className="hv2-feed-row hv2-feed-empty">该分类暂无记录</div>}
            </div>
          </div>
        </div>
      )}
    </Reveal>
  );
}
