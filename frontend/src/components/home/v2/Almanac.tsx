/**
 * 首页 v2 · 写作年历
 * 四项统计（数字滚动）+ 近 14 天热力块 + 周趋势 sparkline 描绘。
 */
import { FileText, Flame, Library, PenLine } from 'lucide-react';
import type { DashboardStats } from '../../../api';
import { CountUp, Reveal, useInView } from './fx';

interface Props {
  stats: DashboardStats | null;
  storyCount: number;
}

/** 近 7 天趋势折线路径（120 x 34 视口） */
function trendPath(points: { chars: number }[]): string {
  if (points.length < 2) return '';
  const w = 120;
  const h = 34;
  const pad = 3;
  const max = Math.max(1, ...points.map((p) => p.chars));
  const step = (w - pad * 2) / (points.length - 1);
  return points
    .map((p, i) => {
      const x = pad + i * step;
      const y = h - pad - (p.chars / max) * (h - pad * 2);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(' ');
}

/** 热力档位：按当日字数占峰值比例分 l1-l4 */
function heatLevel(chars: number, max: number): string {
  if (chars <= 0) return '';
  const r = chars / max;
  if (r <= 0.25) return 'l1';
  if (r <= 0.5) return 'l2';
  if (r <= 0.8) return 'l3';
  return 'l4';
}

export default function Almanac({ stats, storyCount }: Props) {
  const heat = (stats?.heatmap ?? []).slice(-14);
  const heatMax = Math.max(1, ...heat.map((p) => p.chars));
  const trend = stats?.weekly_trend ?? [];
  const path = trendPath(trend);
  const trendView = useInView<HTMLDivElement>(0.4);

  return (
    <Reveal delay={60}>
      <div className="hv2-almanac" aria-label="写作年历">
        <div className="hv2-stat">
          <span className="ic hv2-g1"><PenLine size={16} /></span>
          <div>
            <div className="lb">今天写了</div>
            <div className="vl"><CountUp value={stats?.today_chars ?? 0} /> 字</div>
          </div>
        </div>
        <div className="hv2-stat">
          <span className="ic hv2-g2"><Flame size={16} /></span>
          <div>
            <div className="lb">连续创作</div>
            <div className="vl"><CountUp value={stats?.streak_days ?? 0} /> 天</div>
          </div>
        </div>
        <div className="hv2-stat">
          <span className="ic hv2-g3"><FileText size={16} /></span>
          <div>
            <div className="lb">累计字数</div>
            <div className="vl"><CountUp value={stats?.total_chars ?? 0} /></div>
          </div>
        </div>
        <div className="hv2-stat">
          <span className="ic hv2-g4"><Library size={16} /></span>
          <div>
            <div className="lb">作品数量</div>
            <div className="vl"><CountUp value={storyCount} /> 部</div>
          </div>
        </div>

        {heat.length > 0 && (
          <>
            <div className="hv2-divider" />
            <div className="hv2-heat" title="近 14 天写作热力">
              {heat.map((p, i) => (
                <i
                  key={p.date}
                  className={heatLevel(p.chars, heatMax)}
                  style={{ animationDelay: `${0.5 + i * 0.045}s` }}
                />
              ))}
            </div>
          </>
        )}

        {path && (
          <div
            ref={trendView.ref}
            className={`hv2-trend ${trendView.inView ? 'in' : ''}`}
            title="近 7 天写作趋势"
          >
            <span className="tl">近 7 天</span>
            <svg width="120" height="34" viewBox="0 0 120 34" fill="none" aria-hidden="true">
              <path d={path} stroke="var(--c-brand-hover)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
        )}
      </div>
    </Reveal>
  );
}
