/**
 * 全书规划生成视图（排印中）：确认舱内替代旧 ProgressBlock 的大版生成态。
 *
 * 设计对齐 docs/design/market-generating-view-v1.html（方案A 整页接管的弹窗化）：
 * 左侧三阶段步骤（真实信号推进，不做假进度），右侧实时字数 / 已用时 / 预计剩余
 * + 进度条 + 落纸墨行动画。进度条只在首 token 后以真实输出量估算，里程碑
 * （解析 95 / 落盘 100）切真实值——与「进度只走真实信号」的既有纪律一致。
 */
import { Loader2, Printer } from 'lucide-react';
import './printing.css';

/** 全书规划 JSON 的典型体量（字），进度条与 ETA 的估算基准 */
const EXPECT_CHARS = 8000;

interface Props {
  /** 作品名（预填书名或「你的作品」） */
  title: string;
  /** 已输出字符数（真实流式累计） */
  chars: number;
  /** 真实里程碑进度：10 首token / 95 解析 / 100 落盘 */
  progress: number;
  /** 已用时（秒，调用方计时） */
  elapsedSec: number;
  /** 生成来源说明（如「已注入市场扫榜拆解参考」），展示在底部提示 */
  source?: string;
  onAbort: () => void;
}

export default function PrintingView({ title, chars, progress, elapsedSec, source, onAbort }: Props) {
  const streaming = progress < 95;
  // 阶段推进：①提交（进入即完成）→ ②编排中（流式期间）→ ③解析落盘（首 token 满 95 后）
  const stage = progress >= 95 ? 2 : 1;

  // 进度条：首 token 前 10% 地板；流式期按真实输出量推进（封顶 90）；
  // 解析/落盘切真实里程碑。不做纯时间驱动的假百分比。
  const fill = progress >= 95 ? progress : Math.min(90, 10 + (chars / EXPECT_CHARS) * 80);

  const eta = (() => {
    if (progress >= 95) return '即将完成';
    if (chars < 400 || elapsedSec < 5) return '估算中…';
    const rate = chars / elapsedSec;
    if (rate < 2) return '估算中…';
    const remain = Math.max(0, Math.round((EXPECT_CHARS - chars) / rate));
    if (remain <= 12) return '即将完成';
    const m = Math.floor(remain / 60);
    const s = remain % 60;
    return m > 0 ? `约 ${m} 分 ${s} 秒` : `约 ${s} 秒`;
  })();

  const mm = String(Math.floor(elapsedSec / 60)).padStart(2, '0');
  const ss = String(elapsedSec % 60).padStart(2, '0');

  const stages = [
    { name: '提交创作需求', desc: '一句话 + 预填设定 + 规划参数已就绪' },
    { name: '编排概要 → 圣经 → 大纲', desc: '流式生成全书规划 JSON，字数实时累计' },
    { name: '解析、落盘与云存档', desc: '容错解析 → 草稿落盘 → 历史建书留档' },
  ];

  return (
    <div className="hpr">
      {/* 左：排印进度 */}
      <div className="hpr-card hpr-stages-card">
        <div className="hpr-card-t">
          <Printer size={14} />
          排印进度
          <span className="hpr-card-tag">三阶段自动推进</span>
        </div>
        <div className="hpr-stages">
          {stages.map((s, i) => (
            <div key={i} className={`hpr-stage ${i < stage ? 'ok' : i === stage ? 'on' : ''}`}>
              <span className="hpr-stage-ic">
                {i < stage ? '✓' : i === stage ? <Loader2 size={12} className="hpr-spin" /> : i + 1}
              </span>
              <span className="hpr-stage-tx">
                <b>{s.name}</b>
                <span>{s.desc}</span>
              </span>
            </div>
          ))}
        </div>
        <div className="hpr-stages-foot">
          <div className="hpr-hint">
            正在排印：<b>《{title || '你的作品'}》</b>
            {source ? <><br />{source}</> : <><br />完成后此页自动切换为成样预览，无需滚动查找</>}
          </div>
          <button className="hpr-abort" onClick={onAbort}>取消</button>
        </div>
      </div>

      {/* 右：实时数据 */}
      <div className="hpr-card hpr-live">
        <div className="hpr-nums">
          <div className="hpr-num">
            <div className="v">
              {chars.toLocaleString()}
              <small>字</small>
            </div>
            <div className="k">已生成字数</div>
          </div>
          <div className="hpr-num">
            <div className="v v-plain">{mm}:{ss}</div>
            <div className="k">已用时</div>
          </div>
          <div className="hpr-num">
            <div className="v v-plain v-eta">{eta}</div>
            <div className="k">预计剩余</div>
          </div>
        </div>
        <div className="hpr-bar">
          <i style={{ width: `${fill}%` }} />
        </div>
        <div className="hpr-bar-cap">
          <span>{streaming ? '正在编排全书规划…' : '正在解析与落盘…'}</span>
          <span>{Math.round(fill)}%</span>
        </div>
        <div className="hpr-ink" aria-hidden>
          <i /><i /><i /><i />
        </div>
      </div>
    </div>
  );
}
