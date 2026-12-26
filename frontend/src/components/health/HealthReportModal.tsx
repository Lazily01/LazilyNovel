import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Bookmark, Check, ChevronDown, ChevronRight, FileText, Flag, Info, Users } from 'lucide-react';
import AppModal from '../shared/AppModal';
import { PopupProgress } from '../shared/PandaCompanion';
import { errorMessage } from '../../lib/errors';
import { getHealthReport, type HealthReport, type HealthExcerpt } from '../../lib/api/health';

interface Props {
  open: boolean;
  storyId: number;
  storyTitle?: string;
  initialFinding?: string;
  onClose: () => void;
}

const groups = { 角色出场: Users, 伏笔埋收: Bookmark, 章节字数: FileText, 章节缺口: Flag };
const labels = { warn: '待核对', draft: '草稿', pass: '正常', done: '已核对', all: '全部' };
type Filter = keyof typeof labels;
type Finding = {
  id: string;
  group: keyof typeof groups;
  level: 'red' | 'yellow' | 'green' | 'blue' | 'draft';
  title: string;
  line: string;
  heading?: string;
  description: string;
  tip: string;
  evidence?: HealthExcerpt[];
};

function findings(report: HealthReport): Finding[] {
  const rows: Finding[] = [];
  for (const c of report.characters) {
    const hits = c.evidence ?? [];
    const count = hits.reduce((sum, e) => sum + e.times, 0);
    const keys = new Set(hits.map(e => e.key));
    const name = c.candidate || (keys.size === 1 ? hits[0].key : '');
    rows.push({
      id: 'person-' + rows.length, group: '角色出场', level: c.level, title: c.name || '未命名角色',
      line: c.level === 'green' && hits.length ? '姓名已匹配 · ' + hits.length + ' 章提及' : c.label,
      heading: count ? (name ? '正文里有 ' + count + ' 处“' + name + '”' : c.name + ' · 共提及 ' + count + ' 次') : c.name,
      description: c.candidate
        ? '人物卡登记为“' + c.name + '”，正文中未匹配到完整姓名。找到了可能的简称，请核对是否为同一人。'
        : count ? '人物卡“' + c.name + '”的姓名或别名最近一次出现在第 ' + c.last_chapter + ' 章。' : '正文中暂未找到人物卡登记的姓名或别名。',
      tip: c.candidate ? '确认是同一人后，可把“' + c.candidate + '”作为别名。若只是回忆、转述，仍需核实是否实际出场。'
        : '对照人物卡和出场计划，确认正文是否使用了别名。提及姓名不一定表示人物在场。',
      evidence: hits,
    });
  }
  for (const f of report.foreshadowing) {
    const plan = [f.setup && '第 ' + f.setup + ' 章埋设', f.payoff && '第 ' + f.payoff + ' 章回收'].filter(Boolean).join(' · ');
    rows.push({
      id: 'seed-' + rows.length, group: '伏笔埋收', level: f.level, title: f.seed || '未命名伏笔',
      line: plan || f.label, description: f.label + '。' + (f.evidence?.length ? '下方标出与计划重合的文字。' : ''),
      tip: f.level === 'red' ? '请对照回收章，确认线索是否已揭晓、回收计划是否延后，或记录尚未更新。'
        : '请结合上下文确认线索是否已经交代。文字匹配只能帮助定位，换一种说法也可能已埋好伏笔。',
      evidence: f.evidence,
    });
  }
  for (const c of report.chapters) {
    rows.push({
      id: 'words-' + c.number, group: '章节字数', level: c.level, title: '第 ' + c.number + ' 章 ' + c.title,
      line: c.chars + ' 字 · 目标 ' + c.target + ' 字', description: c.label,
      tip: '对照本章情节，看看是否有内容遗漏或段落重复。有意安排的长短章可以直接标记已核对。', evidence: c.evidence,
    });
  }
  for (const c of report.drafts ?? []) {
    rows.push({
      id: 'draft-' + c.number, group: '章节字数', level: 'draft', title: '第 ' + c.number + ' 章 · ' + c.title,
      line: '篇幅过短，疑似草稿', heading: '这一章只有 ' + c.chars + ' 个字符',
      description: '全章仅有少量数字，暂按草稿单列，不计入已写章数，也不据此判定伏笔超期。',
      tip: '请确认是否为占位内容。写入正文并保存后，重新打开检查即可更新进度。', evidence: c.evidence,
    });
  }
  for (const n of report.gaps) {
    rows.push({
      id: 'gap-' + n, group: '章节缺口', level: 'red', title: '缺第 ' + n + ' 章', line: '章号不连续',
      description: '章节目录中未找到第 ' + n + ' 章。', tip: '核对章节目录，确认是否跳号、合并或遗漏章节。',
    });
  }
  return rows;
}

function Evidence({ excerpts }: { excerpts: HealthExcerpt[] }) {
  const [index, setIndex] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const quote = excerpts[index];
  if (!quote) return null;
  const { context, key } = quote;
  const at = Math.max(0, context.indexOf(key));
  const start = Math.max(0, at - 35);
  const end = at + key.length + 60;
  const excerpt = context.slice(start, end).trim();
  const short = (start ? '…' : '') + excerpt + (end < context.length ? '…' : '');
  const content = expanded ? context : short;
  return (
    <>
      <section>
        <h3>相关原文</h3>
        {excerpts.length > 1 && <div className="hl-chapters">
          {excerpts.map((e, i) => (
            <button key={e.number} aria-pressed={index === i} onClick={() => { setIndex(i); setExpanded(false); }}>
              第 {e.number} 章{e.times > 0 && ' · ' + e.times + ' 次'}
            </button>
          ))}
        </div>}
      </section>
      <div className="hl-evidence">
        <div className="hl-row">
          <span>第 {quote.number} 章 · {quote.title}</span>
          {short !== context && <button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? '收起上下文' : '查看上下文'}<ChevronDown size={14} />
          </button>}
        </div>
        <p>{key ? content.split(key).map((part, i) => <span key={i}>{i > 0 && <mark>{key}</mark>}{part}</span>) : content}</p>
      </div>
    </>
  );
}

function useReview(report: HealthReport | null, storyTitle: string | undefined, onClose: () => void, initialFinding?: string) {
  const written = report?.summary.written ?? 0;
  const target = report?.summary.target_words;
  const drafts = report?.drafts ?? [];
  const [scope, setScope] = useState(false);
  const includeDrafts = scope || !written;
  const [done, setDone] = useState(new Set<string>());
  const [selected, setSelected] = useState(initialFinding || '');
  const rows = useMemo(() => report ? findings(report).filter(r => includeDrafts || r.level !== 'draft') : [], [includeDrafts, report]);
  const status = (r: Finding) => {
    if (done.has(r.id)) return 'done';
    if (r.level === 'draft') return 'draft';
    return r.level === 'red' || r.level === 'yellow' ? 'warn' : 'pass';
  };
  const [chosenFilter, setFilter] = useState<Filter | null>(null);
  const filter = chosenFilter ?? (!written ? 'draft' : rows.some(r => r.level === 'red' || r.level === 'yellow') ? 'warn' : 'all');
  const visible = rows.filter(r => filter === 'all' || status(r) === filter);
  const current = visible.find(r => r.id === selected || r.title === selected) ?? visible[0];
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { activeRef.current?.scrollIntoView?.({ block: 'nearest' }); }, [current?.id, filter]);

  function changeFilter(value: Filter) {
    setFilter(value);
    setSelected('');
  }

  function toggle(row: Finding) {
    const next = new Set(done);
    if (next.has(row.id)) next.delete(row.id);
    else next.add(row.id);
    setDone(next);
    if (filter !== 'all') setSelected(visible[visible.indexOf(row) + 1]?.id ?? '');
  }

  const meta = [storyTitle, includeDrafts && drafts.length ? written + ' 章正文 + ' + drafts.length + ' 章草稿' : '已写 ' + written + ' 章',
    '目标 ' + target?.toLocaleString('zh-CN') + ' 字/章'].filter(Boolean).join(' · ');
  const actions = drafts.length > 0 && written > 0 && (
    <select aria-label="检查范围" value={includeDrafts ? 'drafts' : 'written'} onChange={e => {
      const include = e.target.value === 'drafts';
      setScope(include);
      if (include) changeFilter('draft');
      else { setFilter(null); setSelected(''); }
    }}>
      <option value="written">已写 {written} 章</option>
      <option value="drafts">含草稿 · 共 {written + drafts.length} 章</option>
    </select>
  );
  const footer = (
    <div className="hl-row">
      <span><Info size={14} />不调用模型，标记仅在本次检查生效。</span>
      <span aria-live="polite">{rows.filter(r => done.has(r.id)).length} 项已核对<button className="popup-secondary" onClick={onClose}>关闭</button></span>
    </div>
  );
  const body = (
    <>
      <div className="hl-filters">
        {(Object.keys(labels) as Filter[]).filter(k => k !== 'draft' || (includeDrafts && drafts.length > 0)).map(k => (
          <button key={k} aria-pressed={filter === k} onClick={() => changeFilter(k)}>
            {labels[k]}<b>{rows.filter(r => k === 'all' || status(r) === k).length}</b>
          </button>
        ))}
      </div>
      <div className="hl-body">
        <div className="hl-list">
          {(Object.keys(groups) as Finding['group'][]).map(group => {
            const Icon = groups[group];
            const items = visible.filter(r => r.group === group);
            return items.length > 0 && <section key={group}>
              <h3><Icon size={14} />{group}<span>{items.length}</span></h3>
              {items.map(r => (
                <button key={r.id} ref={r === current ? activeRef : undefined} aria-pressed={r === current}
                  className={'hl-item ' + (done.has(r.id) ? 'done' : r.level)} onClick={() => setSelected(r.id)}>
                  <i /><span><strong>{r.title}</strong><small>{r.level === 'red' && '需处理 · '}{r.line}</small></span><ChevronRight size={15} />
                </button>
              ))}
            </section>;
          })}
          {!current && <p className="hl-empty">这里暂时没有记录</p>}
        </div>
        {current ? <article key={current.id}>
          <div>
            <div className="hl-status">
              <span className={'hl-badge ' + status(current)}>{current.level === 'red' && !done.has(current.id) ? '需处理' : current.level === 'blue' && !done.has(current.id) ? '未到计划章' : labels[status(current)]}</span>
              {current.group}
            </div>
            <h2>{current.heading || current.title}</h2>
            <p>{current.description}</p>
          </div>
          <Evidence excerpts={current.evidence ?? []} />
          <div><h3>核对建议</h3><p>{current.tip}</p></div>
          <div className="hl-controls">
            <button className="popup-secondary" disabled={visible.length < 2} onClick={() => setSelected(visible[(visible.indexOf(current) + 1) % visible.length].id)}>下一项<ArrowRight size={14} /></button>
            <button className="popup-primary" onClick={() => toggle(current)}><Check size={15} />{done.has(current.id) ? '撤销标记' : '标记已核对'}</button>
          </div>
        </article> : <article>
          <p className="hl-empty">{rows.length ? '本组暂无检查项' : '未发现字数或章号异常，暂无人物与伏笔记录。'}</p>
          {filter !== 'all' && <button className="popup-secondary" onClick={() => changeFilter('all')}>查看全部</button>}
        </article>}
      </div>
    </>
  );
  return { meta, actions, footer, body };
}

export default function HealthReportModal({ open, storyId, storyTitle, onClose, initialFinding }: Props) {
  return open ? <ReportLoader initialFinding={initialFinding} key={storyId} storyId={storyId} storyTitle={storyTitle} onClose={onClose} /> : null;
}

function ReportLoader({ storyId, storyTitle, onClose, initialFinding }: Omit<Props, 'open'>) {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    getHealthReport(storyId)
      .then(data => { if (active) setReport(data); })
      .catch((err: unknown) => { if (active) setError(errorMessage(err, '暂时无法读取检查数据')); });
    return () => { active = false; };
  }, [storyId, retry]);

  const review = useReview(report, storyTitle, onClose, initialFinding);
  const ready = report && (report.summary.written > 0 || !!report.drafts?.length);
  return (
    <AppModal title="一致性检查" description={ready ? review.meta : '核对章节记录、角色出场与伏笔计划。'}
      mascot onClose={onClose} size="4xl" className="hl-modal"
      actions={ready && review.actions} footer={ready && review.footer}>
      {ready ? review.body : error ? (
        <div className="p-7" role="alert"><h3>这次检查没有完成</h3><p>{error}</p>
          <button className="popup-secondary mt-5" onClick={() => { setError(''); setRetry(n => n + 1); }}>重新检查</button>
        </div>
      ) : report ? (
        <div className="p-7"><h3>先有正文，再做检查</h3><p>写下第一章后，再核对字数、角色出场和伏笔进度。</p></div>
      ) : <PopupProgress label="正在核对全书记录…" />}
    </AppModal>
  );
}
