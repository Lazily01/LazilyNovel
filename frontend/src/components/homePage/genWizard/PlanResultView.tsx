/**
 * 全书规划结果预览（纵向三段：① 开篇概要 / ② 人物与设定 / ③ 卷章大纲）。
 *
 * 从 GenWizardModal 结果页抽出，一句话向导与扫榜拍板页共用，
 * 保证两条建书链路的「付印前最后一眼」看到同样的完整信息。
 * 纯展示组件：折叠状态内部自持，不依赖弹窗。
 *
 * 版式要点（2026-09 改版）：不再左右两栏对撞——左栏塞字典型内容、右栏塞卷章，
 * 体量差五倍，结果是左栏滚三屏、右栏空半屏。改成纵向三段按阅读顺序展开，
 * 层级靠留白与字号建立，不靠堆卡片。
 */
import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { WizardOutline } from './types';

/** 书目头补充事实（向导手里的表单值；扫榜侧可不传，只显示能算出来的卷/章数） */
export interface PlanMeta {
  length?: string;
  genre?: string;
  audience?: string;
  viewpoint?: string;
  platform?: string;
  wordsPerChapter?: number;
}

export default function PlanResultView({ outline, meta }: { outline: WizardOutline; meta?: PlanMeta }) {
  // 卷折叠：默认只展开第一卷（几十章全铺开，一进屏就被大纲淹没），右上角可一键全展开
  const [openVols, setOpenVols] = useState<Set<number>>(() => new Set([0]));

  const toggleVol = (vi: number) =>
    setOpenVols((prev) => {
      const next = new Set(prev);
      if (next.has(vi)) next.delete(vi);
      else next.add(vi);
      return next;
    });

  const bible = outline.bible;
  const p = bible?.protagonist;
  // 字段按「配对标对」排序：两列网格里左右一一对应，读起来成组
  const heroRows: [string, string | undefined][] = [
    ['性格', p?.personality],
    ['核心恐惧', p?.fear],
    ['动机', p?.motivation],
    ['内心渴望', p?.desire],
    ['开篇处境', p?.starting_state],
    ['行为驱动', p?.drive],
    ['成长弧线', p?.arc],
    ['说话节奏', p?.speech],
    ['小动作', p?.mannerism],
    ['感知清单', p?.senses],
  ];
  const heroFilled = heroRows.filter(([, v]) => !!v);

  const cast = bible?.supporting_cast ?? [];
  const agents = bible?.emotion_agents ?? [];
  const rules = bible?.world_rules ?? [];
  const fores = bible?.foreshadowing_plan ?? [];
  const hasBible = !!(p?.name || bible?.core_conflict || cast.length || agents.length || rules.length || fores.length);

  const volCount = outline.outline.length;
  const chapCount = outline.outline.reduce((n, v) => n + (v.chapters?.length ?? 0), 0);
  const allOpen = volCount > 0 && openVols.size >= volCount;

  const facts = [
    [meta?.length, meta?.genre].filter(Boolean).join(' · '),
    `共 ${volCount} 卷 ${chapCount} 章`,
    meta?.wordsPerChapter ? `每章 ${meta.wordsPerChapter} 字` : '',
    meta?.audience ? `读者 ${meta.audience}` : '',
    meta?.viewpoint ? `视角 ${meta.viewpoint}` : '',
    meta?.platform ? `平台 ${meta.platform}` : '',
  ].filter(Boolean);

  return (
    <div className="hwz-plan">
      {/* 书目头：书名只出现这一次，左对齐（居中会跟下方左对齐正文不同轴） */}
      <div className="hwz-masthead">
        <h3>{outline.title}</h3>
        {outline.style_note && <p className="st">{outline.style_note}</p>}
        {facts.length > 0 && (
          <div className="facts">
            {facts.map((f, i) => (
              <span key={i}>{f}</span>
            ))}
          </div>
        )}
      </div>

      {/* ① 开篇概要：编辑式导语——衬线加大号 + 留白，不做卡片不做彩色边 */}
      {outline.premise && (
        <section className="hwz-block">
          <div className="hwz-block-h">
            <span className="no">①</span>
            <h4>开篇概要</h4>
          </div>
          <p className="hwz-lede">{outline.premise}</p>
        </section>
      )}

      {/* ② 人物与设定：主角主档整宽（字段两列对齐）+ 其余紧凑多列 */}
      {hasBible && (
        <section className="hwz-block">
          <div className="hwz-block-h">
            <span className="no">②</span>
            <h4>人物与设定</h4>
            <span className="cnt">全书地基</span>
          </div>

          {p?.name && heroFilled.length > 0 && (
            <div className="hwz-hero">
              <div className="hwz-hero-h">
                <span className="who">主角 · {p.name}</span>
              </div>
              <dl className="hwz-profile">
                {heroFilled.map(([k, v]) => (
                  <div className="row" key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}

          <div className="hwz-asides">
            {bible?.core_conflict && (
              <div className="blk">
                <div className="k">核心冲突</div>
                <ul>
                  <li>{bible.core_conflict}</li>
                </ul>
              </div>
            )}
            {rules.length > 0 && (
              <div className="blk">
                <div className="k">世界观规则</div>
                <ul>
                  {rules.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              </div>
            )}
            {cast.length > 0 && (
              <div className="blk">
                <div className="k">关键配角</div>
                <ul>
                  {cast.map((c, i) => (
                    <li key={i}>
                      <b>{c.name}</b>
                      {c.role && <span>（{c.role}）</span>}
                      {c.function && <span>{c.function}</span>}
                      {c.contempt && <span className="q">轻蔑台词：{c.contempt}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {agents.length > 0 && (
              <div className="blk">
                <div className="k">情绪代理人</div>
                <ul>
                  {agents.map((a, i) => (
                    <li key={i}>
                      <b>{a.name}</b>
                      {a.feedback && <span>（{a.feedback}）</span>}
                      {a.habit && <span>{a.habit}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {fores.length > 0 && (
              <div className="blk">
                <div className="k">伏笔计划</div>
                <ul>
                  {fores.map((f, i) => (
                    <li key={i}>
                      「{f.seed}」第{f.setup_chapter}章埋 → 第{f.payoff_chapter}章收：{f.payoff}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </section>
      )}

      {/* ③ 卷章大纲：整宽双列，不设高度上限（旧版 max-height 会把章节直接切掉） */}
      {volCount > 0 && (
        <section className="hwz-block">
          <div className="hwz-block-h">
            <span className="no">③</span>
            <h4>卷章大纲</h4>
            <span className="cnt">
              {volCount} 卷 · {chapCount} 章
            </span>
            <button
              type="button"
              className="act"
              onClick={() => setOpenVols(allOpen ? new Set() : new Set(outline.outline.map((_, i) => i)))}
            >
              {allOpen ? '全部收起' : '全部展开'}
            </button>
          </div>
          <div className="hwz-vols">
            {outline.outline.map((vol, vi) => {
              const open = openVols.has(vi);
              return (
                <div className={`hwz-volbox${open ? ' on' : ''}`} key={vi}>
                  <button type="button" className="hd" onClick={() => toggleVol(vi)}>
                    <ChevronDown size={14} className="cv" />
                    <span className="vn">{vol.volume}</span>
                    <span className="vc">{vol.chapters.length} 章</span>
                  </button>
                  {open && (
                    <ol>
                      {vol.chapters.map((ch, ci) => (
                        <li key={ci}>
                          <span className="cn">{ci + 1}</span>
                          <span className="ct">
                            <b>{ch.name}</b>
                            {ch.summary && <span>{ch.summary}</span>}
                          </span>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
