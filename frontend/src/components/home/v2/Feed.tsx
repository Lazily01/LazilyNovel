/**
 * 首页 v2 · 创作动态（单卡）
 * 2026-09-07 合并 TaskTray（任务/完成记录）+ HistoryBuild（历史建书）：
 * 一张实线卡片、统一行样式，去除原双虚线托盘的补丁感。
 * 任务区（进行中/完成）固定在顶部；历史建书区可按来源筛选。
 */
import { useEffect, useRef, useState } from 'react';
import { BarChart3, BookOpenCheck, BrainCircuit, CheckCircle2, History as HistoryIcon } from 'lucide-react';
import { toast } from 'sonner';
import type { Story } from '../../../lib/api';
import { getStory, listStoryDrafts, type StoryDraftItem, type StoryDraftKind } from '../../../lib/api';
import { getGraphStatus } from '../../../lib/api/stories';
import { getScriptOutline } from '../../../lib/api/scriptWriting';
import { LS_KEYS, lsGetJSON, lsSetJSON } from '../../../lib/persist';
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
  /** 完成记录（绿勾+相对时间），不复用 progress */
  doneAt?: number;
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

/* ── 任务区：轮询 + 完成记录（localStorage 持久） ── */

interface DoneRecord {
  label: string;
  at: number;
}

function loadDone(): DoneRecord[] {
  return lsGetJSON<DoneRecord[]>(LS_KEYS.taskDone) ?? [];
}

function fmtAgo(at: number): string {
  const m = Math.floor((Date.now() - at) / 60_000);
  if (m < 1) return '刚刚';
  if (m < 60) return `${m} 分钟前`;
  return `${Math.floor(m / 60)} 小时前`;
}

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
  /* 任务区状态 */
  const [tasks, setTasks] = useState<TaskItem[] | null>(null);
  const [done, setDone] = useState<DoneRecord[]>(loadDone);
  const prevActiveIds = useRef<Set<string>>(new Set());
  const lastStatusRef = useRef<Record<string, string>>({});

  /* 历史建书区状态 */
  const [items, setItems] = useState<StoryDraftItem[] | null>(null);
  const [kind, setKind] = useState<'' | StoryDraftKind>('');
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    let active = true;

    const collect = async () => {
      const collected: TaskItem[] = [];
      // 1) 图谱记忆抽取中（分析引擎 running；进度 = 已同步章 / 总章）
      await Promise.all(
        stories.map(async (s) => {
          try {
            const g = await getGraphStatus(s.id);
            // 记录每次轮询的最近任务终态：只认真完成（暂停/取消不算，避免伪造“已同步”）
            lastStatusRef.current[`graph-${s.id}`] = g.last_status ?? '';
            if (g.analyzing) {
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
      // 2) 短剧骨架生成中（大纲 pending，后端 progress 落库）
      await Promise.all(
        stories
          .filter((s) => s.length_type === 'script')
          .map(async (s) => {
            try {
              const o = await getScriptOutline(s.id);
              if (o.pending) {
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
                {onOpenMarket && (
                  <button className="hv2-feed-act" onClick={onOpenMarket}>
                    {candidatesDone ? '去建书' : running ? '继续' : '去拍板'}
                  </button>
                )}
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
              label: (
                <>
                  《{title}》规划已生成，还没确认
                  {onOpenGenWrite && (
                    <button className="hv2-feed-act" onClick={onOpenGenWrite}>
                      继续
                    </button>
                  )}
                </>
              ),
            });
          }
        }
      } catch { /* 忽略损坏草稿 */ }
      // 5) 完成记录：上一轮进行中、这一轮消失 → 记完成（仅图谱/骨架类）
      if (active) {
        const currentIds = new Set(collected.map((i) => i.id));
        const finishedIds = [...prevActiveIds.current].filter(
          (id) => !currentIds.has(id) && (id.startsWith('graph-') || id.startsWith('script-')),
        );
        if (finishedIds.length > 0) {
          const nextDone: DoneRecord[] = [];
          for (const fid of finishedIds) {
            // 图谱任务消失 ≠ 完成：只有上次终态是 completed 才记绿勾
            if (fid.startsWith('graph-')) {
              const st = lastStatusRef.current[fid] ?? '';
              if (st !== 'completed' && st !== 'completed_with_errors') continue;
            }
            const sid = Number(fid.split('-')[1]);
            const story = stories.find((s) => s.id === sid);
            if (story) {
              nextDone.push({
                label: fid.startsWith('graph-')
                  ? `《${story.title}》记忆已同步`
                  : `《${story.title}》短剧骨架已生成`,
                at: Date.now(),
              });
            }
          }
          if (nextDone.length > 0) {
            setDone((prev) => {
              const merged = [...nextDone, ...prev].slice(0, 5);
              lsSetJSON(LS_KEYS.taskDone, merged);
              return merged;
            });
          }
        }
        prevActiveIds.current = new Set(
          collected.filter((i) => i.id.startsWith('graph-') || i.id.startsWith('script-')).map((i) => i.id),
        );
      }
      setTasks(collected);
    };

    void collect();
    const timer = window.setInterval(() => active && void collect(), POLL_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [stories, refreshKey, onOpenMarket, onOpenGenWrite]);

  useEffect(() => {
    listStoryDrafts()
      .then(setItems)
      .catch(() => setItems([]));
  }, []);

  /* 历史区可见行（筛选 + 展开） */
  const filtered = kind ? (items ?? []).filter((i) => i.kind === kind) : (items ?? []);
  const visible = expanded ? filtered : filtered.slice(0, 3);

  const taskRowsActive = tasks?.length ?? 0;
  const hasHistory = (items?.length ?? 0) > 0;
  const rowCount = taskRowsActive + done.length + (hasHistory ? 1 : 0);
  if (!tasks || rowCount === 0) return null;

  const goStory = async (id: number) => {
    try {
      const story = await getStory(id);
      onOpenStory(story);
    } catch {
      toast.error('作品不存在或已删除');
    }
  };

  return (
    <Reveal delay={30}>
      <section className="hv2-feed" aria-label="创作动态">
        <div className="hv2-feed-head">
          <span className="hv2-feed-title">
            <HistoryIcon size={14} /> 创作动态
          </span>
          {hasHistory && (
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
          )}
        </div>
        <div className="hv2-feed-body">
          {tasks?.map((t) => (
            <div key={t.id} className="hv2-feed-row">
              {t.icon}
              <span className="hv2-feed-lbl">{t.label}</span>
              {typeof t.progress === 'number' ? (
                <>
                  <span className="hv2-feed-bar"><i style={{ width: `${Math.max(4, t.progress)}%` }} /></span>
                  <span className="hv2-feed-pct">{t.progress}%</span>
                  {t.progressNote && <span className="hv2-feed-note">{t.progressNote}</span>}
                </>
              ) : (
                <span className="hv2-feed-spin" aria-label="进行中" />
              )}
            </div>
          ))}
          {done.map((d) => (
            <div key={d.label + d.at} className="hv2-feed-row">
              <CheckCircle2 size={14} className="text-emerald-500 shrink-0" />
              <span className="hv2-feed-lbl">{d.label}</span>
              <span className="hv2-feed-time">{fmtAgo(d.at)}</span>
            </div>
          ))}
          {visible.map((d) => (
            <div key={d.id} className="hv2-feed-row">
              <BookOpenCheck
                size={13}
                style={d.kind === 'market_candidates' ? { color: 'var(--c-brand-brown, #8a5a32)' } : { color: 'var(--c-brand-hover)' }}
              />
              <span className="hv2-feed-lbl">《{d.title}》</span>
              <span className={`hv2-feed-tag ${d.status === 'created' ? 'done' : ''}`}>
                {d.kind === 'market_candidates' ? '扫榜' : '一句话'} ·{' '}
                {d.status === 'created' ? '已建书' : '待建书'}
              </span>
              <span className="hv2-feed-time">{fmtTime(d.updated_at)}</span>
              {d.status === 'created' && d.story_id ? (
                <button className="hv2-feed-act" onClick={() => void goStory(d.story_id!)}>去写作</button>
              ) : d.kind === 'gen_wizard' ? (
                <button className="hv2-feed-act" onClick={onOpenGenWrite}>打开向导</button>
              ) : (
                <button className="hv2-feed-act" onClick={() => onNavigate('market')}>恢复候选</button>
              )}
            </div>
          ))}
          {hasHistory && visible.length === 0 && (
            <div className="hv2-feed-row hv2-feed-empty">该分类暂无记录</div>
          )}
        </div>
        {hasHistory && filtered.length > 3 && (
          <div className="hv2-feed-more" onClick={() => setExpanded((v) => !v)}>
            {expanded ? '收起' : `查看全部(${filtered.length})`}
          </div>
        )}
      </section>
    </Reveal>
  );
}
