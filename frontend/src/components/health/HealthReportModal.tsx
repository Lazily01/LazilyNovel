/**
 * 一致性检查报告弹窗：全书健康检查（零 LLM）。
 * 伏笔埋收 / 角色消失 / 字数异常 / 章节缺口，红黄绿三色。
 */
import { useEffect, useState } from 'react';
import { BookOpen, CircleCheck, Flag, Users, Zap } from 'lucide-react';
import AppModal from '../shared/AppModal';
import PandaCompanion, { PopupProgress } from '../shared/PandaCompanion';
import { errorMessage } from '../../lib/errors';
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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError('');
    setReport(null);
    getHealthReport(storyId)
      .then((data) => { if (active) setReport(data); })
      .catch((err: unknown) => { if (active) setError(errorMessage(err, '暂时无法读取检查数据')); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open, storyId, retry]);

  if (!open) return null;
  const s = report?.summary;
  return (
    <AppModal title="一致性检查" description={s ? `已写 ${s.written} 章 · 目标 ${s.target_words} 字/章` : '核对章节记录、角色出场与伏笔计划。'} mascot onClose={onClose} size="3xl" className="hl-modal"
      footer={<div className="flex items-center justify-between gap-3"><span className="text-xs text-stone-500">根据作品记录检查，不调用模型。</span><button className="popup-secondary" onClick={onClose}>关闭</button></div>}
    >
      <div className="popup-compose">
        <PandaCompanion scene="review" title="一起检查稿子">
          提示是检查线索。<br />结合正文，决定如何修改。
        </PandaCompanion>
        <div className="min-w-0">
      {loading ? (
        <PopupProgress label="正在核对全书记录…" />
      ) : error ? (
        <div className="p-7" role="alert"><h3 className="text-base font-medium text-stone-800">这次检查没有完成</h3><p className="mt-3 text-sm leading-7 text-stone-600">{error}</p><button className="popup-secondary mt-5" onClick={() => setRetry((n) => n + 1)}>重新检查</button></div>
      ) : !report ? (
        <div className="p-7 text-sm text-stone-600">尚未读取到检查结果。</div>
      ) : report.summary.written === 0 ? (
        <div className="p-7"><h3 className="text-base font-medium text-stone-800">先有正文，再做检查</h3><p className="mt-3 text-sm leading-7 text-stone-600">写下第一章后，再核对字数、角色出场和伏笔进度。</p></div>
      ) : (
        <>
          <div className="hl-summary">
            <div className="hl-stat red"><b>{s!.red}</b><span>红 · 需处理</span></div>
            <div className="hl-stat yellow"><b>{s!.yellow}</b><span>黄 · 预警</span></div>
            <div className="hl-stat green"><b>{s!.green}</b><span>绿 · 正常</span></div>
          </div>
          {s!.total > 0 && s!.red === 0 && s!.yellow === 0 && (
            <div className="hl-allgood"><CircleCheck size={15} className="popup-success-mark" /> 结构项未发现异常（不含正文语义核对）</div>
          )}
          <p className="hl-scope">只核对伏笔埋设、角色出场、字数与章号；正文语义冲突请让助手做自检。</p>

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
                <div className="hl-none">{report.characters.length === 0 ? '暂无角色出场记录' : '未发现角色出场预警'}</div>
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
        </div>
      </div>
    </AppModal>
  );
}
