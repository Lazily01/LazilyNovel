/**
 * 首页 v2 · 稿纸页眉：日期（左）+ 写作统计（右，精简行）
 * 统计来自 dashboard stats；数字滚动复用 fx.CountUp。
 * 2026-09-07 与作者对齐：统计上移首屏、右对齐收敛，标签精炼。
 */
import { FileText, Flame, Library, PenLine } from 'lucide-react';
import type { DashboardStats } from '../../../lib/api';
import { CountUp } from './fx';

interface Props {
  stats: DashboardStats | null;
  storyCount: number;
}

function todayLabel(): string {
  const d = new Date();
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日 · 周${'日一二三四五六'[d.getDay()]}`;
}

/** 近 7 天柱状（取最后 7 天，最高柱高亮） */
function bars(points: { chars: number }[]): { chars: number; hi: boolean }[] {
  const last = points.slice(-7);
  const max = Math.max(1, ...last.map((p) => p.chars));
  return last.map((p) => ({ chars: p.chars, hi: p.chars === max && p.chars > 0 }));
}

export default function Markline({ stats, storyCount }: Props) {
  const trend = bars(stats?.weekly_trend ?? []);
  const totalWan = (stats?.total_chars ?? 0) / 10000;

  return (
    <div className="hv2-markline">
      <span className="hv2-markline-date">{todayLabel()}</span>
      <div className="hv2-markline-stats">
        <span className="hv2-ms">
          <span className="hv2-ms-lb">今天</span>
          <span className="hv2-ms-vl">
            <PenLine size={15} />
            <CountUp value={stats?.today_chars ?? 0} />
            <small>字</small>
          </span>
        </span>
        <span className="hv2-ms">
          <span className="hv2-ms-lb">连续</span>
          <span className="hv2-ms-vl">
            <Flame size={15} />
            <CountUp value={stats?.streak_days ?? 0} />
            <small>天</small>
          </span>
        </span>
        <span className="hv2-ms">
          <span className="hv2-ms-lb">累计</span>
          <span className="hv2-ms-vl">
            <FileText size={15} />
            <CountUp value={totalWan} decimals={1} />
            <small>万字</small>
          </span>
        </span>
        <span className="hv2-ms">
          <span className="hv2-ms-lb">作品</span>
          <span className="hv2-ms-vl">
            <Library size={15} />
            <CountUp value={storyCount} />
            <small>部</small>
          </span>
        </span>
        {trend.length > 0 && (
          <span className="hv2-ms">
            <span className="hv2-ms-lb">近7天</span>
            <span className="hv2-ms-bars" title="近 7 天写作趋势">
              {trend.map((b, i) => (
                <i
                  key={i}
                  className={b.hi ? 'hi' : ''}
                  style={{
                    height: `${Math.max(14, (b.chars / Math.max(1, ...trend.map((x) => x.chars))) * 100)}%`,
                  }}
                  title={`${b.chars} 字`}
                />
              ))}
            </span>
          </span>
        )}
      </div>
    </div>
  );
}
