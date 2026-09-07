/**
 * 首页 v3 · 书桌卡墙（作品驾驶舱核心）
 * 每本书一张卡：写作规模 + 记忆同步进度条 + 状态标签（同步中/已建/待同步/整理有误），
 * hover 上浮 +「继续写」按钮变主色。与世界观驾驶舱同一设计语言。
 *
 * 数据懒加载：先渲染卡，getGraphStatus 每本并行异步补齐（不拖慢首屏）；
 * 30s 轻刷新让「同步中」的进度条活起来。
 */
import { useEffect, useState } from 'react';
import type { Story } from '../../../lib/api';
import { getGraphStatus, type GraphStatus } from '../../../lib/api/stories';
import { mangaThumbUrl } from '../../../lib/api/manga';
import { Reveal } from './fx';

interface Props {
  stories: Story[];
  /** 外部刷新信号（任务完成/导航回来时立即重查） */
  refreshKey?: number;
  onSelect: (s: Story) => void;
}

type StatusMap = Record<number, GraphStatus | null>;

/** 封面渐变四色轮换（teal/green/olive/orange，与 3D 书同族） */
const COV_CLASSES = ['c1', 'c2', 'c3', 'c4'];

export default function DeskGrid({ stories, refreshKey = 0, onSelect }: Props) {
  const [status, setStatus] = useState<StatusMap>({});

  useEffect(() => {
    let active = true;
    const collect = () => {
      void Promise.all(
        stories.map(async (s) => {
          try {
            const g = await getGraphStatus(s.id);
            if (active) setStatus((prev) => ({ ...prev, [s.id]: g }));
          } catch {
            if (active) setStatus((prev) => ({ ...prev, [s.id]: null }));
          }
        }),
      );
    };
    collect();
    const timer = window.setInterval(() => active && collect(), 30_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [stories, refreshKey]);

  if (stories.length === 0) return null;

  return (
    <Reveal delay={40}>
      <div className="hv2-sec">
        <span className="hv2-sec-t">我的书桌</span>
        <span className="hv2-sec-hint">每本书的进度 · 记忆 · 状态，一眼扫完</span>
      </div>
      <div className="hv2-desk">
        {stories.map((s) => {
          const g = status[s.id];
          const total = s.chapter_count ?? 0;
          const synced = g?.synced_chapter_numbers?.length ?? 0;
          const pct = total > 0 ? Math.min(100, Math.round((synced / total) * 100)) : 0;
          const hasError = g?.last_status === 'completed_with_errors';
          const coverUrl = s.cover_image ? mangaThumbUrl(s.cover_image, 480) : null;
          return (
            <div
              key={s.id}
              className="hv2-dcard"
              onClick={() => onSelect(s)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onSelect(s);
              }}
            >
              {hasError && <span className="hv2-dcard-badge">整理有误</span>}
              <div className={`hv2-dcard-cov ${COV_CLASSES[s.id % 4]}`}>
                {coverUrl ? <img src={coverUrl} alt={s.title} /> : <span>{s.title}</span>}
              </div>
              <div className="hv2-dcard-nm">{s.title}</div>
              <div className="hv2-dcard-mt">
                {s.chapter_count != null && `${s.chapter_count} 章`}
                {s.total_words != null && ` · ${(s.total_words / 10000).toFixed(1)} 万字`}
                {s.genre && ` · ${s.genre}`}
              </div>
              <div className="hv2-dcard-pr">
                <i style={{ width: `${pct}%` }} />
              </div>
              <div className="hv2-dcard-st">
                {g == null ? null : g.analyzing ? (
                  <span className="hv2-dtag sync">记忆同步中 {pct}%</span>
                ) : hasError ? (
                  <span className="hv2-dtag bad">上次整理有误 · 可重试</span>
                ) : g.built ? (
                  <span className="hv2-dtag ok">
                    记忆 {g.character_count} 角色 · {g.foreshadowing_count} 伏笔
                  </span>
                ) : (
                  <span className="hv2-dtag idle">记忆待同步</span>
                )}
              </div>
              <button
                className="hv2-dcard-go"
                onClick={(e) => {
                  e.stopPropagation();
                  onSelect(s);
                }}
              >
                继续写
              </button>
            </div>
          );
        })}
      </div>
    </Reveal>
  );
}
