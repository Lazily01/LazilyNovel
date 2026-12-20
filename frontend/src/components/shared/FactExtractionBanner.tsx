/**
 * 事实抽取全局进度横幅：世界观/记忆分析进行时，页面顶部常驻 spinner+进度条。
 * 轮询 /build-graph-active：progress 封顶 99（收尾仍在跑），
 * status 从 processing 跳回 idle 时切「分析完成」态并于 1.5s 后自动消失；
 * 可手动隐藏（本次会话）。
 */
import { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Loader2, X } from 'lucide-react';import { getActiveBuildTask } from '../../lib/api/graph';

interface Task {
  status?: string;
  progress?: number;
  message?: string;
}

export default function FactExtractionBanner({
  storyId,
  embedded = false,
}: {
  storyId: number;
  embedded?: boolean;
}) {
  const [task, setTask] = useState<Task | null>(null);
  const [hidden, setHidden] = useState(false);
  const wasProcessingRef = useRef(false);

  useEffect(() => {
    if (!storyId) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async () => {
      try {
        const t = await getActiveBuildTask(storyId);
        if (!alive) return;
        if (t.status === 'processing') {
          wasProcessingRef.current = true;
          setTask(t);
          // 收尾阶段（进度 99）加快轮询，尽快捕捉到完成跳变
          timer = setTimeout(poll, (t.progress ?? 0) >= 99 ? 2000 : 8000);
        } else if (wasProcessingRef.current) {
          // 任务刚结束：短暂显示完成态后消失，让用户感知到分析完成
          wasProcessingRef.current = false;
          setTask({ ...t, status: 'completed', progress: 100 });
          timer = setTimeout(() => setTask(null), 1500);
        } else {
          setTask(null);
        }
      } catch {
        // 静默：接口失败不打扰
      }
    };

    void poll();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [storyId]);

  if (!task || hidden) return null;

  const done = task.status === 'completed';
  const pct = Math.min(100, Math.max(0, task.progress ?? 0));
  const chapterMatch = task.message?.match(/第\s*(\d+)\s*章/);
  const chapterText = chapterMatch ? ` · 第${chapterMatch[1]}章` : '';

  return (
    <div
      className={`fe-banner${embedded ? ' fe-banner--embedded' : ''}${done ? ' fe-done' : ''}`}
      role="status"
    >
      <span className="fe-ic">
        {done ? <CheckCircle2 size={13} /> : <Loader2 size={13} className="animate-spin" />}
      </span>
      <span className="fe-text">
        {done
          ? `世界观分析完成${chapterText}`
          : `正在分析世界观${chapterText} · ${pct}%`}
      </span>
      {!done && (
        <span className="fe-track">
          <span className="fe-fill" style={{ width: `${pct}%` }} />
        </span>
      )}
      <button className="fe-x" onClick={() => setHidden(true)} title="本次隐藏">
        <X size={11} />
      </button>
    </div>
  );
}
