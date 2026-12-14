/**
 * 全书规划结果：先回答“写什么”，再让作者按需展开完整资料并支持就地轻改。
 *
 * 首屏保留核心故事、章节推进和代表人物；故事圣经、完整人物卡、
 * 卷章大纲、伏笔账本放进同一份完整规划，避免一进页面就被长列表淹没。
 * 传了 onUpdateOutline 时，允许作者直接在本地微调书名、冲突、角色名及单章大纲，
 * 不必每次小改动都花钱重摇整版。
 */
import { useState } from 'react';
import { Check, ChevronDown, ChevronUp, Pencil, X } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { WizardOutline } from './types';

/** 书目头补充事实（向导手里的表单值；扫榜侧可不传，只显示能算出来的卷/章数）。 */
export interface PlanMeta {
  length?: string;
  genre?: string;
  audience?: string;
  viewpoint?: string;
  platform?: string;
  wordsPerChapter?: number;
}

type PlanTab = 'story' | 'bible' | 'cast' | 'chapters' | 'dna' | 'beats' | 'foreshadow';

const TAB_LABELS: Array<{ key: PlanTab; label: string }> = [
  { key: 'story', label: '完整故事' },
  { key: 'bible', label: '故事圣经' },
  { key: 'cast', label: '人物卡' },
  { key: 'chapters', label: '章节大纲' },
  { key: 'dna', label: '角色DNA' },
  { key: 'beats', label: '情绪节拍' },
  { key: 'foreshadow', label: '伏笔账本' },
];

/** 后台预生成的创作材料；与建书请求提交的是同一份原文。 */
export interface PlanMaterials {
  dna?: string;
  beats?: string;
}

function initialOf(name: string): string {
  return name.trim().slice(0, 1) || '人';
}

/** 模型常把「第N章」写进章名或章摘要：渲染时剥掉，避免「第 1 章 · 第1章 假账现形」这种重复。 */
function stripChapterNo(text: string | undefined): string {
  return (text || '')
    .replace(/^\s*第\s*[0-9一二三四五六七八九十百千零两]+\s*章\s*[·:：、,，.。\-—]?\s*/, '')
    .trim();
}

export default function PlanResultView({
  outline,
  meta,
  materials,
  onUpdateOutline,
}: {
  outline: WizardOutline;
  meta?: PlanMeta;
  /** 角色DNA / 情绪节拍表正文：有内容才在「完整规划」里出现对应 tab。 */
  materials?: PlanMaterials | null;
  /** 可选：允许直接在审阅页修改书名 / 冲突 / 人物 / 单章大纲并同步写回草稿 */
  onUpdateOutline?: (next: WizardOutline) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<PlanTab>('story');

  // 就地轻编辑状态：一次只打开一个局部编辑器，保持页面安静克制
  const [editingPromise, setEditingPromise] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [premiseDraft, setPremiseDraft] = useState('');
  const [conflictDraft, setConflictDraft] = useState('');

  // castKey: 'protagonist' | `cast:${idx}`
  const [editingCastKey, setEditingCastKey] = useState<string | null>(null);
  const [castNameDraft, setCastNameDraft] = useState('');
  const [castDescDraft, setCastDescDraft] = useState('');

  const [editingChapterKey, setEditingChapterKey] = useState<string | null>(null);
  const [chapNameDraft, setChapNameDraft] = useState('');
  const [chapSummaryDraft, setChapSummaryDraft] = useState('');

  const bible = outline.bible;
  const protagonist = bible?.protagonist;
  const cast = bible?.supporting_cast ?? [];
  const agents = bible?.emotion_agents ?? [];
  const rules = bible?.world_rules ?? [];
  const foreshadows = bible?.foreshadowing_plan ?? [];
  const fullStory = bible?.full_story?.trim() || '';
  const fullStoryParagraphs = fullStory.split(/\n+/).map((p) => p.trim()).filter(Boolean);
  const volumes = outline.outline ?? [];
  const chapters = volumes.flatMap((volume) =>
    (volume.chapters ?? []).map((chapter) => ({ ...chapter, volume: volume.volume })),
  );

  const facts = [
    [meta?.length, meta?.genre].filter(Boolean).join(' · '),
    chapters.length > 0 ? `${volumes.length} 卷 · ${chapters.length} 章` : '',
    meta?.wordsPerChapter ? `每章 ${meta.wordsPerChapter} 字` : '',
    meta?.audience ? `读者 ${meta.audience}` : '',
    meta?.viewpoint ? `视角 ${meta.viewpoint}` : '',
    meta?.platform ? `平台 ${meta.platform}` : '',
    (protagonist?.name || cast.length > 0)
      ? `核心人物 ${(protagonist?.name ? 1 : 0) + cast.length} 人`
      : '',
    foreshadows.length > 0 ? `伏笔 ${foreshadows.length} 条` : '',
  ].filter(Boolean);

  const keyChapters = chapters.length <= 4
    ? chapters
    : [0, Math.floor(chapters.length / 3), Math.floor((chapters.length * 2) / 3), chapters.length - 1]
        .filter((index, position, values) => values.indexOf(index) === position)
        .map((index) => chapters[index]);

  const allCastEntries = [
    ...(protagonist?.name ? [{
      key: 'protagonist' as const,
      index: -1,
      name: protagonist.name,
      role: '主角',
      description: protagonist.desire || protagonist.motivation || protagonist.drive || protagonist.personality,
      fear: protagonist.fear,
      speech: protagonist.speech,
    }] : []),
    ...cast.map((person, idx) => ({
      key: `cast:${idx}` as const,
      index: idx,
      name: person.name || '未命名角色',
      role: person.role || '关键角色',
      description: person.function || person.desire || person.drive,
      fear: person.fear,
      speech: person.speech,
    })),
  ];
  const castCards = allCastEntries.slice(0, 3);

  const hasBible = Boolean(
    protagonist?.name || bible?.core_conflict || rules.length > 0
    || protagonist?.desire || protagonist?.fear || protagonist?.speech,
  );
  const materialDocs: Partial<Record<PlanTab, string>> = {
    dna: materials?.dna?.trim() || '',
    beats: materials?.beats?.trim() || '',
  };

  const availableTabs = TAB_LABELS.filter(({ key }) => {
    if (key === 'story') return Boolean(fullStory || outline.premise);
    if (key === 'bible') return hasBible;
    if (key === 'cast') return allCastEntries.length > 0 || agents.length > 0;
    if (key === 'chapters') return chapters.length > 0;
    if (key === 'dna' || key === 'beats') return Boolean(materialDocs[key]);
    return foreshadows.length > 0;
  });

  const selectedTab = availableTabs.some((tab) => tab.key === activeTab) ? activeTab : 'story';
  const expandedSummary = [
    '故事圣经',
    '人物卡',
    '章节大纲',
    materialDocs.dna ? '角色DNA' : '',
    materialDocs.beats ? '情绪节拍' : '',
    '伏笔账本',
  ].filter(Boolean).join(' · ');

  const openPromiseEditor = () => {
    setTitleDraft(outline.title || '');
    setPremiseDraft(outline.premise || '');
    setConflictDraft(bible?.core_conflict || '');
    setEditingPromise(true);
  };

  const savePromiseEdit = () => {
    if (!onUpdateOutline) return;
    const nextTitle = titleDraft.trim() || outline.title;
    const nextPremise = premiseDraft.trim() || outline.premise;
    const nextConflict = conflictDraft.trim();
    onUpdateOutline({
      ...outline,
      title: nextTitle,
      premise: nextPremise,
      bible: {
        ...(outline.bible ?? {}),
        ...(nextConflict ? { core_conflict: nextConflict } : {}),
      },
    });
    setEditingPromise(false);
  };

  const openCastEditor = (person: typeof allCastEntries[number]) => {
    setEditingCastKey(person.key);
    setCastNameDraft(person.name);
    setCastDescDraft(person.description || '');
  };

  const saveCastEdit = (person: typeof allCastEntries[number]) => {
    if (!onUpdateOutline) return;
    const trimmedName = castNameDraft.trim();
    if (!trimmedName) return;
    const trimmedDesc = castDescDraft.trim();
    if (person.key === 'protagonist') {
      const nextProtagonist = {
        ...(bible?.protagonist ?? {}),
        name: trimmedName,
        ...(trimmedDesc ? { desire: trimmedDesc } : {}),
      };
      onUpdateOutline({
        ...outline,
        bible: { ...(outline.bible ?? {}), protagonist: nextProtagonist },
      });
    } else {
      const nextCast = [...(bible?.supporting_cast ?? [])];
      if (nextCast[person.index]) {
        nextCast[person.index] = {
          ...nextCast[person.index],
          name: trimmedName,
          ...(trimmedDesc ? { function: trimmedDesc } : {}),
        };
      }
      onUpdateOutline({
        ...outline,
        bible: { ...(outline.bible ?? {}), supporting_cast: nextCast },
      });
    }
    setEditingCastKey(null);
  };

  const openChapterEditor = (volIdx: number, chIdx: number, name: string, summary: string) => {
    setEditingChapterKey(`${volIdx}:${chIdx}`);
    setChapNameDraft(name);
    setChapSummaryDraft(summary);
  };

  const saveChapterEdit = (volIdx: number, chIdx: number) => {
    if (!onUpdateOutline) return;
    const nextName = chapNameDraft.trim();
    const nextSummary = chapSummaryDraft.trim();
    if (!nextName || !nextSummary) return;
    const nextVolumes = (outline.outline ?? []).map((vol, vi) =>
      vi !== volIdx
        ? vol
        : {
            ...vol,
            chapters: (vol.chapters ?? []).map((ch, ci) =>
              ci === chIdx ? { ...ch, name: nextName, summary: nextSummary } : ch,
            ),
          },
    );
    onUpdateOutline({ ...outline, outline: nextVolumes });
    setEditingChapterKey(null);
  };

  const renderCastCard = (person: typeof allCastEntries[number], detailed = false) => {
    const isEditing = editingCastKey === person.key;
    return (
      <article className="hwz-cast-card" key={`${person.key}-${person.name}`}>
        <span className="avatar" aria-hidden="true">{initialOf(person.name)}</span>
        <div className="body">
          {isEditing ? (
            <div className="hwz-inline-editor">
              <input
                type="text"
                value={castNameDraft}
                onChange={(e) => setCastNameDraft(e.target.value)}
                aria-label={`${person.name}名称`}
                placeholder="角色名"
              />
              <textarea
                rows={2}
                value={castDescDraft}
                onChange={(e) => setCastDescDraft(e.target.value)}
                aria-label={`${person.name}定位`}
                placeholder="角色定位/驱动力"
              />
              <div className="hwz-inline-actions">
                <button type="button" className="save" onClick={() => saveCastEdit(person)}>
                  <Check size={11} /> 完成
                </button>
                <button type="button" onClick={() => setEditingCastKey(null)}>
                  <X size={11} /> 取消
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="flex items-start justify-between gap-2">
                <div className="name">{person.name}</div>
                {onUpdateOutline && (
                  <button
                    type="button"
                    className="hwz-inline-edit-btn"
                    aria-label={`编辑${person.name}`}
                    onClick={() => openCastEditor(person)}
                  >
                    <Pencil size={11} />
                  </button>
                )}
              </div>
              <div className="role">{person.role}</div>
              {person.description && <p>{person.description}</p>}
              {detailed && person.fear && <p>恐惧：{person.fear}</p>}
              {detailed && person.speech && <p>说话：{person.speech}</p>}
            </>
          )}
        </div>
      </article>
    );
  };

  return (
    <div className={`hwz-plan-result${expanded ? ' is-expanded' : ''}`}>
      <section className="hwz-plan-promise">
        <div className="flex items-center justify-between gap-2">
          <span className="eyebrow">这本书讲什么</span>
          {onUpdateOutline && !editingPromise && (
            <button
              type="button"
              className="hwz-inline-edit-btn"
              onClick={openPromiseEditor}
            >
              <Pencil size={11} /> 轻改书名与核心冲突
            </button>
          )}
        </div>
        {editingPromise ? (
          <div className="hwz-inline-editor mt-2">
            <input
              type="text"
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              aria-label="书名"
              placeholder="书名"
            />
            <textarea
              rows={2}
              value={premiseDraft}
              onChange={(e) => setPremiseDraft(e.target.value)}
              aria-label="一句话前提"
              placeholder="故事前提与看点"
            />
            <textarea
              rows={2}
              value={conflictDraft}
              onChange={(e) => setConflictDraft(e.target.value)}
              aria-label="核心冲突"
              placeholder="核心冲突（选填）"
            />
            <div className="hwz-inline-actions">
              <button type="button" className="save" onClick={savePromiseEdit}>
                <Check size={12} /> 保存修改
              </button>
              <button type="button" onClick={() => setEditingPromise(false)}>
                <X size={12} /> 取消
              </button>
            </div>
          </div>
        ) : (
          <>
            <h3>{outline.title}</h3>
            {fullStoryParagraphs.length === 0 && (
              <p>{outline.premise || '规划已生成。'}</p>
            )}
          </>
        )}
        {outline.style_note && <span className="style-note">{outline.style_note}</span>}
        {facts.length > 0 && (
          <div className="facts" aria-label="规划信息">
            {facts.map((fact) => <span key={fact}>{fact}</span>)}
          </div>
        )}
      </section>

      {fullStoryParagraphs.length > 0 && (
        <section className="hwz-plan-story">
          <div className="section-head">
            <div>
              <h4>完整故事</h4>
              <p>先看整本书从哪里开始、为什么会走到结局。</p>
            </div>
            <span>{fullStoryParagraphs.length} 段</span>
          </div>
          <div className="story-excerpt">
            {fullStoryParagraphs.slice(0, 2).map((paragraph, index) => (
              <p key={index}>{paragraph}</p>
            ))}
          </div>
        </section>
      )}

      {keyChapters.length > 0 && (
        <section className="hwz-plan-points">
          <div className="section-head">
            <div>
              <h4>主线推进</h4>
              <p>从章节大纲里抽出几个关键落点。</p>
            </div>
            <span>{chapters.length} 章</span>
          </div>
          <div className="point-grid">
            {keyChapters.map((chapter, index) => (
              <article className="point" key={`${chapter.volume}-${chapter.name}-${index}`}>
                <strong>第 {chapters.indexOf(chapter) + 1} 章 · {stripChapterNo(chapter.name)}</strong>
                <span>{stripChapterNo(chapter.summary)}</span>
              </article>
            ))}
          </div>
        </section>
      )}

      {castCards.length > 0 && (
        <section className="hwz-plan-cast">
          <div className="section-head">
            <div>
              <h4>核心人物</h4>
              <p>先认识推动这本书的三个人{onUpdateOutline ? ' · 可直接点右上铅笔改名或微调' : ''}。</p>
            </div>
            <span>完整人物卡可展开</span>
          </div>
          <div className="cast-grid">{castCards.map((person) => renderCastCard(person))}</div>
        </section>
      )}

      <button
        type="button"
        className="hwz-plan-expand"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
      >
        <span>{expanded ? '收起完整规划' : '展开完整规划'}</span>
        <small>{expandedSummary}</small>
        {expanded ? <ChevronUp size={15} aria-hidden="true" /> : <ChevronDown size={15} aria-hidden="true" />}
      </button>

      {expanded && (
        <section className="hwz-full-plan">
          <header>
            <div>
              <h4>完整规划</h4>
              <p>资料都在这里，不会因为首屏精简而丢失{onUpdateOutline ? '；人物和单章大纲可直接修改' : ''}。</p>
            </div>
            <button type="button" onClick={() => setExpanded(false)}>收起</button>
          </header>

          <div className="tabs" role="tablist" aria-label="完整规划分类">
            {availableTabs.map((tab) => (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selectedTab === tab.key}
                className={selectedTab === tab.key ? 'active' : ''}
                onClick={() => setActiveTab(tab.key)}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="tab-body" role="tabpanel">
            {selectedTab === 'story' && (
              <div className="story-full">
                {(fullStoryParagraphs.length > 0 ? fullStoryParagraphs : [outline.premise]).map((paragraph, index) => (
                  <p key={index}>{paragraph}</p>
                ))}
              </div>
            )}

            {selectedTab === 'bible' && (
              <div className="bible-grid">
                <article className="plan-block">
                  <h5>{protagonist?.name ? `主角 · ${protagonist.name}` : '主角档案'}</h5>
                  <dl className="profile-grid">
                    {([
                      ['欲望', protagonist?.desire || protagonist?.motivation],
                      ['恐惧', protagonist?.fear],
                      ['性格', protagonist?.personality],
                      ['开篇处境', protagonist?.starting_state],
                      ['成长弧线', protagonist?.arc],
                      ['说话方式', protagonist?.speech],
                    ] as Array<[string, string | undefined]>).filter(([, value]) => value).map(([label, value]) => (
                      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
                    ))}
                  </dl>
                </article>
                <article className="plan-block">
                  <h5>世界与冲突</h5>
                  {bible?.core_conflict && <p className="core-conflict">{bible.core_conflict}</p>}
                  {rules.length > 0 && (
                    <ul>{rules.map((rule) => <li key={rule}>{rule}</li>)}</ul>
                  )}
                </article>
              </div>
            )}

            {selectedTab === 'cast' && (
              <div className="cast-grid full">
                {allCastEntries.map((person) => renderCastCard(person, true))}
                {agents.map((agent) => (
                  <article className="hwz-cast-card" key={`agent-${agent.name}`}>
                    <span className="avatar" aria-hidden="true">{initialOf(agent.name || '')}</span>
                    <div className="body">
                      <div className="name">{agent.name || '情绪代理人'}</div>
                      <div className="role">情绪反馈</div>
                      {agent.feedback && <p>{agent.feedback}</p>}
                      {agent.habit && <p>习惯：{agent.habit}</p>}
                    </div>
                  </article>
                ))}
              </div>
            )}

            {selectedTab === 'chapters' && (
              <div className="volume-list">
                {volumes.map((volume, volumeIndex) => (
                  <section key={`${volume.volume}-${volumeIndex}`}>
                    <header>
                      <h5>{volume.volume}</h5>
                      <span>{volume.chapters.length} 章</span>
                    </header>
                    {volume.goal && <p>{volume.goal}</p>}
                    <ol>
                      {volume.chapters.map((chapter, chapterIndex) => {
                        const chKey = `${volumeIndex}:${chapterIndex}`;
                        const editingChapter = editingChapterKey === chKey;
                        return (
                          <li key={`${chapter.name}-${chapterIndex}`}>
                            <span>{chapterIndex + 1}</span>
                            {editingChapter ? (
                              <div className="hwz-inline-editor">
                                <input
                                  type="text"
                                  value={chapNameDraft}
                                  onChange={(e) => setChapNameDraft(e.target.value)}
                                  aria-label={`第${chapterIndex + 1}章章名`}
                                  placeholder="章名"
                                />
                                <textarea
                                  rows={2}
                                  value={chapSummaryDraft}
                                  onChange={(e) => setChapSummaryDraft(e.target.value)}
                                  aria-label={`第${chapterIndex + 1}章摘要`}
                                  placeholder="本章剧情摘要"
                                />
                                <div className="hwz-inline-actions">
                                  <button type="button" className="save" onClick={() => saveChapterEdit(volumeIndex, chapterIndex)}>
                                    <Check size={11} /> 保存章节
                                  </button>
                                  <button type="button" onClick={() => setEditingChapterKey(null)}>
                                    <X size={11} /> 取消
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0 flex-1">
                                  <b>{chapter.name}</b>
                                  <p>{chapter.summary}</p>
                                </div>
                                {onUpdateOutline && (
                                  <button
                                    type="button"
                                    className="hwz-inline-edit-btn shrink-0"
                                    aria-label={`编辑第${chapterIndex + 1}章`}
                                    onClick={() => openChapterEditor(volumeIndex, chapterIndex, chapter.name, chapter.summary)}
                                  >
                                    <Pencil size={11} /> 改这章
                                  </button>
                                )}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  </section>
                ))}
              </div>
            )}

            {(selectedTab === 'dna' || selectedTab === 'beats') && materialDocs[selectedTab] && (
              <div className="materials-doc chat-markdown">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{materialDocs[selectedTab]}</ReactMarkdown>
              </div>
            )}

            {selectedTab === 'foreshadow' && (
              <ul className="foreshadow-list">
                {foreshadows.map((item, index) => (
                  <li key={`${item.seed}-${index}`}>
                    <span>{item.seed}</span>
                    <small>第 {item.setup_chapter ?? '?'} 章埋 · 第 {item.payoff_chapter ?? '?'} 章收</small>
                    {item.payoff && <p>{item.payoff}</p>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
