/**
 * 作品体检报告弹窗：全书健康检查（零 LLM）。
 * 伏笔埋收 / 角色消失 / 字数异常 / 章节缺口，红黄绿三色。
 */
import { useEffect, useState } from 'react';
import { Activity, BookOpen, CircleCheck, Flag, Loader2, Users, X, Zap } from 'lucide-react';
import AppModal from '../shared/AppModal';
import { getHealthReport, type HealthReport } from '../../lib/api/health';

interface Props {
  open: boolean;
  storyId: number;
  onClose: () => void;
}

const LEVEL_STYLE: Record<string, { dot: string; cls: string }> = {
  red: { dot: 'var(--c-danger)', cls: 'hl-red' },
  yellow: { dot: 'var(--c-warning)', cls: 'hl-yellow' },
  green: { dot: 'var(--c-brand)', cls: 'hl-green' },
  blue: { dot: 'var(--c-border-strong)', cls: 'hl-blue' },
};

function LevelDot({ level }: { level: string }) {
  const s = LEVEL_STYLE[level] ?? LEVEL_STYLE.blue;
  return <span className="hl-dot" style={{ background: s.dot }} />;
}

function Section({ icon, title, count, children }: { icon: React.ReactNode; title: string; count: number; children: React.ReactNode }) {
  return (
    <div className="hl-section">
      <div className="hl-sec-head">
        <span className="hl-sec-title">{icon}{title}</span>
        <span className="hl-sec-count">{count}</span>
      </div>
      {children}
    </div>
  );
}

export default function HealthReportModal({ open, storyId, onClose }: Props) {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    getHealthReport(storyId)
      .then(setReport)
      .catch(() => setReport(null))
      .finally(() => setLoading(false));
  }, [open, storyId]);

  const s = report?.summary;
  return (
    <AppModal onClose={onClose} className="hl-modal">
      <div className="hl-head">
        <div className="hl-head-title">
          <Activity size={16} />
          <span>作品体检</span>
          {s && <span className="hl-head-sub">已写 {s.written} 章 · 目标 {s.target_words} 字/章</span>}
        </div>
        <button className="hl-close" onClick={onClose}><X size={16} /></button>
      </div>

      {loading ? (
        <div className="hl-loading"><Loader2 size={18} className="animate-spin" /> 正在体检全书…</div>
      ) : !report ? (
        <div className="hl-empty">体检失败或没有蓝图数据</div>
      ) : (
        <>
          <div className="hl-summary">
            <div className="hl-stat red"><b>{s!.red}</b><span>红 · 需处理</span></div>
            <div className="hl-stat yellow"><b>{s!.yellow}</b><span>黄 · 预警</span></div>
            <div className="hl-stat green"><b>{s!.green}</b><span>绿 · 正常</span></div>
          </div>
          {s!.red === 0 && s!.yellow === 0 && (
            <div className="hl-allgood"><CircleCheck size={15} /> 体检全绿，继续保持</div>
          )}

          <div className="hl-body">
            <Section icon={<Zap size={13} />} title="伏笔埋收" count={report.foreshadowing.length}>
              {report.foreshadowing.length === 0 ? (
                <div className="hl-none">没有伏笔计划</div>
              ) : (
                report.foreshadowing.map((f, i) => (
                  <div key={i} className={`hl-item ${f.level}`}>
                    <LevelDot level={f.level} />
                    <span className="hl-item-main">{f.seed}</span>
                    <span className="hl-item-label">{f.label}</span>
                  </div>
                ))
              )}
            </Section>

            <Section icon={<Users size={13} />} title="角色出场" count={report.characters.length}>
              {report.characters.filter((c) => c.level !== 'green').length === 0 ? (
                <div className="hl-none">所有角色出场正常</div>
              ) : (
                report.characters.filter((c) => c.level !== 'green').map((c, i) => (
                  <div key={i} className={`hl-item ${c.level}`}>
                    <LevelDot level={c.level} />
                    <span className="hl-item-main">{c.name}</span>
                    <span className="hl-item-label">{c.label}</span>
                  </div>
                ))
              )}
            </Section>

            <Section icon={<BookOpen size={13} />} title="字数异常" count={report.chapters.length}>
              {report.chapters.length === 0 ? (
                <div className="hl-none">各章字数都在目标区间内</div>
              ) : (
                report.chapters.map((c, i) => (
                  <div key={i} className={`hl-item ${c.level}`}>
                    <LevelDot level={c.level} />
                    <span className="hl-item-main">第{c.number}章{c.title ? ` ${c.title}` : ''}</span>
                    <span className="hl-item-label">{c.label}</span>
                  </div>
                ))
              )}
            </Section>

            <Section icon={<Flag size={13} />} title="章节缺口" count={report.gaps.length}>
              {report.gaps.length === 0 ? (
                <div className="hl-none">章号连续无缺口</div>
              ) : (
                <div className={`hl-item red`}>
                  <LevelDot level="red" />
                  <span className="hl-item-main">缺第 {report.gaps.slice(0, 20).join('、')}{report.gaps.length > 20 ? '…' : ''} 章</span>
                </div>
              )}
            </Section>
          </div>
        </>
      )}
    </AppModal>
  );
}
