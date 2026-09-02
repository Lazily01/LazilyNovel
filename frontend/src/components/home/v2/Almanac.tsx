/**
 * 首页 v2 · 写作年历
 * 四项统计（数字滚动，标签在上）+ 近 7 天柱状趋势。
 */
import { FileText, Flame, Library, PenLine } from 'lucide-react';
import type { DashboardStats } from '../../../lib/api';
import { CountUp, Reveal } from './fx';

interface Props {
  stats: DashboardStats | null;
  storyCount: number;
}

/** 近 7 天柱状数据（取最后 7 天，不足则用现有） */
function bars(points: { chars: number }[]): { chars: number; hi: boolean }[] {
  const last = points.slice(-7);
  const max = Math.max(1, ...last.map((p) => p.chars));
  return last.map((p) => ({ chars: p.chars, hi: p.chars === max && p.chars > 0 }));
}

export default function Almanac({ stats, storyCount }: Props) {
  const trend = stats?.weekly_trend ?? [];
  const trendBars = bars(trend);

  return (
    <Reveal delay={60}>
      <div className="hv2-almanac" aria-label="写作年历">
        <div className="hv2-stat">
          <span className="lb">今天写了</span>
          <span className="vl"><PenLine size={16} /> <CountUp value={stats?.today_chars ?? 0} /> <small>字</small></span>
        </div>
        <div className="hv2-divider" />
        <div className="hv2-stat">
          <span className="lb">连续创作</span>
          <span className="vl"><Flame size={16} /> <CountUp value={stats?.streak_days ?? 0} /> <small>天</small></span>
        </div>
        <div className="hv2-divider" />
        <div className="hv2-stat">
          <span className="lb">累计字数</span>
          <span className="vl"><FileText size={16} /> <CountUp value={stats?.total_chars ?? 0} /> <small>字</small></span>
        </div>
        <div className="hv2-divider" />
        <div className="hv2-stat">
          <span className="lb">作品数量</span>
          <span className="vl"><Library size={16} /> <CountUp value={storyCount} /> <small>部</small></span>
        </div>

        {trendBars.length > 0 && (
          <div className="hv2-bars" title="近 7 天写作趋势">
            <span className="tl">近 7 天</span>
            <div className="hv2-bars-plot">
              {trendBars.map((b, i) => (
                <i
                  key={i}
                  className={b.hi ? 'hi' : ''}
                  style={{
                    height: `${Math.max(4, (b.chars / Math.max(1, ...trendBars.map((x) => x.chars))) * 100)}%`,
                    animationDelay: `${0.4 + i * 0.07}s`,
                  }}
                  title={`${b.chars} 字`}
                />
              ))}
            </div>
          </div>
        )}
      </div>
    </Reveal>
  );
}
