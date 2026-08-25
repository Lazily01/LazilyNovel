/**
 * 事实抽取全局进度横幅：世界观/记忆分析进行时，页面顶部常驻 spinner+进度条。
 * 轮询 /build-graph-active（8s），任务完成自动消失；可手动隐藏（本次会话）。
 */
import { useEffect, useState } from 'react';
import { BrainCircuit, Loader2, X } from 'lucide-react';
import { getActiveBuildTask } from '../../lib/api/graph';

interface Task {
  status?: string;
  progress?: number;
  message?: string;
}

export default function FactExtractionBanner({ storyId }: { storyId: number }) {
  const [task, setTask] = useState<Task | null>(null);
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    if (!storyId) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async () => {
      try {
        const t = await getActiveBuildTask(storyId);
        if (!alive) return;
        setTask(t.status === 'processing' ? t : null);
        if (t.status === 'processing') {
          timer = setTimeout(poll, 8000);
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

  const pct = Math.min(100, Math.max(0, task.progress ?? 0));
  const chapterMatch = task.message?.match(/第\s*(\d+)\s*章/);

  return (
    <div className="fe-banner" role="status">
      <span className="fe-spin"><Loader2 size={14} className="animate-spin" /></span>
      <span className="fe-icon"><BrainCircuit size={14} /></span>
      <span className="fe-text">
        正在分析世界观{chapterMatch ? ` · 第${chapterMatch[1]}章` : ''} · {pct}%
      </span>
      <span className="fe-track">
        <span className="fe-fill" style={{ width: `${pct}%` }} />
      </span>
      <button className="fe-x" onClick={() => setHidden(true)} title="本次隐藏">
        <X size={12} />
      </button>
    </div>
  );
}
