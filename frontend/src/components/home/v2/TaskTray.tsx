/**
 * 首页 v2 · 任务中心托盘
 * 汇总分钟级后台任务（图谱记忆抽取 / 短剧骨架生成），进行中实时显示进度条+百分比；
 * 任务完成保留一条「完成」记录（localStorage 持久）；草稿类（拆解/候选/规划）
 * 提供一键恢复入口。空则整个托盘隐藏。
 */
import { useEffect, useRef, useState } from 'react';
import { BarChart3, BrainCircuit, BookOpenCheck, CheckCircle2 } from 'lucide-react';
import type { Story } from '../../../lib/api';
import { getGraphStatus } from '../../../lib/api/stories';
import { getScriptOutline } from '../../../lib/api/scriptWriting';
import { LS_KEYS, lsGetJSON, lsSetJSON } from '../../../lib/persist';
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
  /** 打开市场扫榜（拆解草稿入口） */
  onOpenMarket?: () => void;
  /** 打开一句话建书（规划草稿入口） */
  onOpenGenWrite?: () => void;
}

const POLL_MS = 30_000;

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

export default function TaskTray({ stories, refreshKey = 0, onOpenMarket, onOpenGenWrite }: Props) {
  const [tasks, setTasks] = useState<TaskItem[] | null>(null);
  const [done, setDone] = useState<DoneRecord[]>(loadDone);
  const prevActiveIds = useRef<Set<string>>(new Set());
  const lastStatusRef = useRef<Record<string, string>>({});

  useEffect(() => {
    let active = true;

    const collect = async () => {
      const items: TaskItem[] = [];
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
              items.push({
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
                items.push({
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
          items.push({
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
                  <button className="hv2-tray-btn" onClick={onOpenMarket}>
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
            items.push({
              id: 'wizard-draft',
              icon: <BookOpenCheck size={14} style={{ color: 'var(--c-brand-brown, #8a5a32)' }} />,
              label: (
                <>
                  《{title}》规划已生成，还没确认
                  {onOpenGenWrite && (
                    <button className="hv2-tray-btn" onClick={onOpenGenWrite}>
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
        const currentIds = new Set(items.map((i) => i.id));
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
          items.filter((i) => i.id.startsWith('graph-') || i.id.startsWith('script-')).map((i) => i.id),
        );
      }
      setTasks(items);
    };

    void collect();
    const timer = window.setInterval(() => active && void collect(), POLL_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [stories, refreshKey, onOpenMarket, onOpenGenWrite]);

  if (!tasks || (tasks.length === 0 && done.length === 0)) return null;

  return (
    <Reveal delay={30}>
      <div className="hv2-tray" aria-label="进行中的任务">
        {tasks.map((t) => (
          <div key={t.id} className="hv2-tray-item">
            {t.icon}
            <span className="hv2-tray-label">{t.label}</span>
            {typeof t.progress === 'number' ? (
              <>
                <span className="hv2-tray-bar">
                  <i style={{ width: `${Math.max(4, t.progress)}%` }} />
                </span>
                <span className="hv2-tray-pct">{t.progress}%</span>
                {t.progressNote && <span className="hv2-tray-note">{t.progressNote}</span>}
              </>
            ) : (
              <span className="hv2-tray-spin" aria-label="进行中" />
            )}
          </div>
        ))}
        {done.map((d) => (
          <div key={d.label + d.at} className="hv2-tray-item">
            <CheckCircle2 size={14} className="text-emerald-500 shrink-0" />
            <span className="hv2-tray-label">{d.label}</span>
            <span className="hv2-tray-done">完成 · {fmtAgo(d.at)}</span>
          </div>
        ))}
      </div>
    </Reveal>
  );
}
