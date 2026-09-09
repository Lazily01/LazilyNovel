/**
 * 全书规划结果预览（三区块：概要 / 人物与设定 / 卷章大纲）。
 *
 * 从 GenWizardModal 结果页抽出，一句话向导与扫榜拍板页共用，
 * 保证两条建书链路的「付印前最后一眼」看到同样的完整信息。
 * 纯展示组件：折叠状态内部自持，不依赖弹窗。
 */
import { useState } from 'react';
import type { WizardOutline } from './types';

export default function PlanResultView({ outline }: { outline: WizardOutline }) {
  // 卷折叠状态（默认全展开）
  const [openVols, setOpenVols] = useState<Set<number>>(
    () => new Set(outline.outline.map((_, i) => i)),
  );

  return (
    <div className="hwz-two-col">
      {/* 左：①开篇概要 + ②人物与设定 */}
      <div className="hwz-col">
        <h3 className="hwz-title">{outline.title}</h3>
        <p className="hwz-stylenote">文风：{outline.style_note || '未指定'}</p>
        <div className="hwz-sec">① 开篇概要</div>
        <div className="hwz-premise">
          <div className="pl">一句话主线</div>
          <p>{outline.premise}</p>
        </div>
        {outline.bible && (
          <div className="mt-3">
            <div className="hwz-sec">② 人物与设定（全书地基）</div>
            <div className="hwz-cards-grid">
              {outline.bible.protagonist?.name && (
                <div className="hwz-card">
                  <div className="cl">主角 · {outline.bible.protagonist.name}</div>
                  {outline.bible.protagonist.personality && <p>性格：{outline.bible.protagonist.personality}</p>}
                  {outline.bible.protagonist.motivation && <p>动机：{outline.bible.protagonist.motivation}</p>}
                  {outline.bible.protagonist.starting_state && <p>开篇处境：{outline.bible.protagonist.starting_state}</p>}
                  {outline.bible.protagonist.arc && <p>成长弧线：{outline.bible.protagonist.arc}</p>}
                  {outline.bible.protagonist.fear && <p>核心恐惧：{outline.bible.protagonist.fear}</p>}
                  {outline.bible.protagonist.desire && <p>内心渴望：{outline.bible.protagonist.desire}</p>}
                  {outline.bible.protagonist.drive && <p>行为驱动：{outline.bible.protagonist.drive}</p>}
                  {outline.bible.protagonist.speech && <p>说话节奏：{outline.bible.protagonist.speech}</p>}
                  {outline.bible.protagonist.mannerism && <p>小动作：{outline.bible.protagonist.mannerism}</p>}
                  {outline.bible.protagonist.senses && <p>感知清单：{outline.bible.protagonist.senses}</p>}
                </div>
              )}
              {outline.bible.core_conflict && (
                <div className="hwz-card">
                  <div className="cl">核心冲突</div>
                  <p>{outline.bible.core_conflict}</p>
                </div>
              )}
              {(outline.bible.world_rules?.length ?? 0) > 0 && (
                <div className="hwz-card">
                  <div className="cl">世界观规则</div>
                  <ul>
                    {outline.bible.world_rules!.map((r, i) => (
                      <li key={i}>· {r}</li>
                    ))}
                  </ul>
                </div>
              )}
              {(outline.bible.supporting_cast?.length ?? 0) > 0 && (
                <div className="hwz-card">
                  <div className="cl">关键配角</div>
                  <ul>
                    {outline.bible.supporting_cast!.map((c, i) => (
                      <li key={i}>
                        <b>{c.name}</b>
                        {c.role && <span>（{c.role}）</span>}
                        {c.function && <span>{c.function}</span>}
                        {c.contempt && <span className="hwz-note">轻蔑台词：{c.contempt}</span>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {(outline.bible.emotion_agents?.length ?? 0) > 0 && (
                <div className="hwz-card">
                  <div className="cl">情绪代理人</div>
                  <ul>
                    {outline.bible.emotion_agents!.map((a, i) => (
                      <li key={i}>
                        <b>{a.name}</b>
                        {a.feedback && <span>（{a.feedback}）</span>}
                        {a.habit && <span>{a.habit}</span>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {(outline.bible.foreshadowing_plan?.length ?? 0) > 0 && (
                <div className="hwz-card">
                  <div className="cl">伏笔计划</div>
                  <ul>
                    {outline.bible.foreshadowing_plan!.map((f, i) => (
                      <li key={i}>
                        「{f.seed}」第{f.setup_chapter}章埋 → 第{f.payoff_chapter}章回收：{f.payoff}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* 右：③卷章大纲（横向书架，卷多左右滑动） */}
      <div className="hwz-col">
        <div className="hwz-sec">③ 卷章大纲</div>
        <div className="hwz-shelf-wrap">
          <div className="hwz-shelf">
            {outline.outline.map((vol, vi) => {
              const volOpen = openVols.has(vi);
              return (
                <div
                  key={vi}
                  className={`hwz-vol-card ${volOpen ? 'on' : ''}`}
                  onClick={() =>
                    setOpenVols((prev) => {
                      const n = new Set(prev);
                      if (n.has(vi)) n.delete(vi);
                      else n.add(vi);
                      return n;
                    })
                  }
                >
                  <div className="hwz-vol-h">
                    <span className="hwz-caret">{volOpen ? '▾' : '▸'}</span>
                    <span className="vn">{vol.volume}</span>
                    <span className="vc">{vol.chapters.length} 章</span>
                  </div>
                  {volOpen && (
                    <ol className="hwz-vol-ol">
                      {vol.chapters.map((ch, ci) => (
                        <li key={ci}>
                          <span className="cn">{ci + 1}</span>
                          <span className="ct">
                            <b>{ch.name}</b>
                            {ch.summary}
                          </span>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
