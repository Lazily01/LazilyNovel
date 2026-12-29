/**
 * 全书规划确认视图（温暖编辑部双栏版）：
 * 与 OutlineProgress 共享同一套暖米左栏 + 纯白右栏视觉语言。
 *
 * - 传了 sidebar（GenWizardModal）时渲染双栏，左栏承载摘要 / 准备状态 / 文风 / 开写档位 / 主按钮；
 * - 未传 sidebar（扫榜 PlanGenPanel）时渲染同款无套娃卡片的开放阅读区。
 * - 所有详情 Tab 直接铺在顶层（故事与主线 / 章节大纲 / 核心人物 / 伏笔账本 / 故事圣经 / 角色DNA / 情绪节拍），
 *   不再埋在「展开完整规划 → 再点 Tab」两层后面。
 */
import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Check, Pencil, X } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { WizardOutline } from './types';
import './plan-result.css';

export interface PlanMeta {
  length?: string;
  genre?: string;
  audience?: string;
  viewpoint?: string;
  platform?: string;
  wordsPerChapter?: number;
}

export type PlanTab = 'story' | 'chapters' | 'cast' | 'foreshadow' | 'bible' | 'dna' | 'beats';

const TAB_LABELS: Array<{ key: PlanTab; label: string }> = [
  { key: 'story', label: '故事与主线' },
  { key: 'chapters', label: '章节大纲' },
  { key: 'cast', label: '核心人物' },
  { key: 'foreshadow', label: '伏笔账本' },
  { key: 'bible', label: '故事圣经' },
  { key: 'dna', label: '角色DNA' },
  { key: 'beats', label: '情绪节拍' },
];

export interface PlanMaterials {
  dna?: string;
  beats?: string;
}

function initialOf(name: string): string {
  return name.trim().slice(0, 1) || '人';
}

function stripChapterNo(text: string | undefined): string {
  return (text || '')
    .replace(/^\s*第\s*[0-9一二三四五六七八九十百千零两]+\s*章\s*[·:：、,，.。\-—]?\s*/, '')
    .trim();
}

/** 若模型把整篇故事塞进一段 160+ 字墙面，按句末切分成 2~3 个好读短段。 */
function splitStoryParagraphs(raw: string): string[] {
  const existing = raw.split(/\n+/).map((p) => p.trim()).filter(Boolean);
  if (existing.length > 1) return existing;
  if (existing.length === 0) return [];
  const text = existing[0];
  if (text.length <= 160) return [text];
  const sents = text.match(/[^。！？]+[。！？]?[”’]?/g)?.map((s) => s.trim()).filter(Boolean) ?? [text];
  if (sents.length < 3) return [text];
  const targetLen = Math.ceil(text.length / (text.length > 360 ? 3 : 2));
  const out: string[] = [];
  let buf = '';
  for (const s of sents) {
    buf += s;
    if (buf.length >= targetLen && out.length < 2) {
      out.push(buf.trim());
      buf = '';
    }
  }
  if (buf.trim()) out.push(buf.trim());
  return out;
}

export default function PlanResultView({
  outline,
  meta,
  materials,
  onUpdateOutline,
  sidebar,
  bottomSlot,
  highlightNonce = 0,
  focusTabRequest,
}: {
  outline: WizardOutline;
  meta?: PlanMeta;
  materials?: PlanMaterials | null;
  onUpdateOutline?: (next: WizardOutline) => void;
  /** 可选左栏（GenWizardModal 传入摘要 / 准备状态 / 文风 / 开写档位 / 主 CTA）。 */
  sidebar?: ReactNode;
  /** 可选底部槽位（用于承载微调回执条 + 输入框）。 */
  bottomSlot?: ReactNode;
  /** 微调完成后自增，给变更内容播放一次柔和琥珀高亮。 */
  highlightNonce?: number;
  /** 外部请求切到某个 Tab（例如点回执条里的「查看改动」）。 */
  focusTabRequest?: { tab: PlanTab; nonce: number } | null;
}) {
  const [activeTab, setActiveTab] = useState<PlanTab>('story');

  // 就地轻编辑状态：一次只打开一个局部编辑器
  const [editingPromise, setEditingPromise] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [premiseDraft, setPremiseDraft] = useState('');
  const [conflictDraft, setConflictDraft] = useState('');

  const [editingCastKey, setEditingCastKey] = useState<string | null>(null);
  const [castNameDraft, setCastNameDraft] = useState('');
  const [castDescDraft, setCastDescDraft] = useState('');

  const [editingChapterKey, setEditingChapterKey] = useState<string | null>(null);
  const [chapNameDraft, setChapNameDraft] = useState('');
  const [chapSummaryDraft, setChapSummaryDraft] = useState('');

  const tabBarRef = useRef<HTMLElement | null>(null);
  const tabBtnRefs = useRef<Partial<Record<PlanTab, HTMLButtonElement | null>>>({});
  const lineRef = useRef<HTMLSpanElement | null>(null);

  const bible = outline.bible;
  const protagonist = bible?.protagonist;
  const cast = bible?.supporting_cast ?? [];
  const agents = bible?.emotion_agents ?? [];
  const rules = bible?.world_rules ?? [];
  const foreshadows = bible?.foreshadowing_plan ?? [];
  const fullStory = bible?.full_story?.trim() || '';
  const storyParagraphs = splitStoryParagraphs(fullStory);
  const volumes = outline.outline ?? [];
  const chapters = volumes.flatMap((volume) =>
    (volume.chapters ?? []).map((chapter) => ({ ...chapter, volume: volume.volume })),
  );

  const facts = [
    [meta?.length, meta?.genre].filter(Boolean).join(' · '),
    chapters.length > 0 ? `${volumes.length} 卷 · ${chapters.length} 章` : '',
    meta?.wordsPerChapter ? `每章 ${meta.wordsPerChapter.toLocaleString()} 字` : '',
    meta?.platform ? `平台 ${meta.platform}` : '',
    (protagonist?.name || cast.length > 0)
      ? `核心人物 ${(protagonist?.name ? 1 : 0) + cast.length} 人`
      : '',
    foreshadows.length > 0 ? `伏笔 ${foreshadows.length} 条` : '',
  ].filter(Boolean);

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

  const hasBible = Boolean(
    protagonist?.name || bible?.core_conflict || rules.length > 0
    || protagonist?.desire || protagonist?.fear || protagonist?.speech,
  );
  const materialDocs: Partial<Record<PlanTab, string>> = {
    dna: materials?.dna?.trim() || '',
    beats: materials?.beats?.trim() || '',
  };

  const availableTabs = TAB_LABELS.filter(({ key }) => {
    if (key === 'story') return Boolean(fullStory || outline.premise || chapters.length > 0);
    if (key === 'chapters') return chapters.length > 0;
    if (key === 'cast') return allCastEntries.length > 0 || agents.length > 0;
    if (key === 'foreshadow') return foreshadows.length > 0;
    if (key === 'bible') return hasBible;
    return Boolean(materialDocs[key]);
  });

  const selectedTab = availableTabs.some((tab) => tab.key === activeTab)
    ? activeTab
    : (availableTabs[0]?.key ?? 'story');

  useEffect(() => {
    if (focusTabRequest && availableTabs.some((t) => t.key === focusTabRequest.tab)) {
      setActiveTab(focusTabRequest.tab);
    }
  }, [focusTabRequest, availableTabs]);

  const syncTabLine = useCallback(() => {
    const bar = tabBarRef.current;
    const btn = tabBtnRefs.current[selectedTab];
    const line = lineRef.current;
    if (!bar || !btn || !line) return;
    line.style.width = `${btn.offsetWidth}px`;
    line.style.transform = `translateX(${btn.offsetLeft}px)`;
  }, [selectedTab]);

  useLayoutEffect(() => {
    syncTabLine();
    const bar = tabBarRef.current;
    if (!bar || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(syncTabLine);
    observer.observe(bar);
    window.addEventListener('resize', syncTabLine);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', syncTabLine);
    };
  }, [syncTabLine, availableTabs.length]);

  const countBadge = (key: PlanTab): string => {
    if (key === 'chapters' && chapters.length > 0) return String(chapters.length);
    if (key === 'cast' && allCastEntries.length > 0) return String(allCastEntries.length);
    if (key === 'foreshadow' && foreshadows.length > 0) return String(foreshadows.length);
    return '';
  };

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

  const renderCastRow = (person: typeof allCastEntries[number]) => {
    const isEditing = editingCastKey === person.key;
    return (
      <article className="pr-cast-row" key={`${person.key}-${person.name}`}>
        <span className="pr-cast-av" aria-hidden="true">{initialOf(person.name)}</span>
        <div className="min-w-0">
          {isEditing ? (
            <div className="pr-inline-form" style={{ marginTop: 0 }}>
              <label>
                角色名
                <input
                  type="text"
                  value={castNameDraft}
                  onChange={(e) => setCastNameDraft(e.target.value)}
                  aria-label={`${person.name}名称`}
                  placeholder="角色名"
                />
              </label>
              <label>
                角色定位
                <textarea
                  rows={2}
                  value={castDescDraft}
                  onChange={(e) => setCastDescDraft(e.target.value)}
                  aria-label={`${person.name}定位`}
                  placeholder="角色定位/驱动力"
                />
              </label>
              <div className="pr-inline-actions">
                <button type="button" className="pr-btn-soft" onClick={() => setEditingCastKey(null)}>
                  <X size={12} /> 取消
                </button>
                <button type="button" className="pr-btn-solid" onClick={() => saveCastEdit(person)}>
                  <Check size={12} /> 完成
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="pr-cast-top">
                <div className="min-w-0">
                  <b>{person.name}</b>
                  <small>{person.role}</small>
                </div>
                {onUpdateOutline && (
                  <button
                    type="button"
                    className="pr-cast-edit"
                    aria-label={`编辑${person.name}`}
                    onClick={() => openCastEditor(person)}
                  >
                    <Pencil size={12} />
                  </button>
                )}
              </div>
              {person.description && <p>{person.description}</p>}
              {person.fear && <p>恐惧：{person.fear}</p>}
              {person.speech && <p>说话：{person.speech}</p>}
            </>
          )}
        </div>
      </article>
    );
  };

  const refinedCls = highlightNonce > 0 ? ' is-refined' : '';

  return (
    <div className={`pr-shell hwz-plan-result${sidebar ? '' : ' pr-shell--single'}`}>
      {sidebar && <aside className="pr-side">{sidebar}</aside>}
      <section className="pr-main">
        <div className="pr-book-head">
          <div className="min-w-0 flex-1">
            <h3 className={`pr-book-title${refinedCls}`} key={`title-${highlightNonce}`}>{outline.title}</h3>
            {outline.style_note && <p className="pr-book-style">{outline.style_note}</p>}
            {!sidebar && facts.length > 0 && (
              <div className="pr-book-facts" aria-label="规划信息">
                {facts.map((fact) => <span key={fact}>{fact}</span>)}
              </div>
            )}
          </div>
          {onUpdateOutline && !editingPromise && (
            <button type="button" className="pr-edit-btn" onClick={openPromiseEditor}>
              <Pencil size={12} aria-hidden="true" /> 轻改书名与核心冲突
            </button>
          )}
        </div>

        {editingPromise && (
          <div className="pr-inline-form">
            <label>
              书名
              <input
                type="text"
                maxLength={120}
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                aria-label="书名"
                placeholder="书名"
              />
            </label>
            <label>
              一句话前提
              <textarea
                rows={2}
                value={premiseDraft}
                onChange={(e) => setPremiseDraft(e.target.value)}
                aria-label="一句话前提"
                placeholder="故事前提与看点"
              />
            </label>
            <label>
              核心冲突
              <textarea
                rows={2}
                value={conflictDraft}
                onChange={(e) => setConflictDraft(e.target.value)}
                aria-label="核心冲突"
                placeholder="核心冲突（选填）"
              />
            </label>
            <div className="pr-inline-actions">
              <button type="button" className="pr-btn-soft" onClick={() => setEditingPromise(false)}>
                <X size={12} /> 取消
              </button>
              <button type="button" className="pr-btn-solid" onClick={savePromiseEdit}>
                <Check size={12} /> 保存修改
              </button>
            </div>
          </div>
        )}

        {availableTabs.length > 0 && (
          <nav className="pr-tabs" role="tablist" aria-label="完整规划分类" ref={tabBarRef}>
            <span className="pr-tab-line" ref={lineRef} aria-hidden="true" />
            {availableTabs.map((tab) => {
              const badge = countBadge(tab.key);
              const isActive = selectedTab === tab.key;
              return (
                <button
                  key={tab.key}
                  ref={(el) => { tabBtnRefs.current[tab.key] = el; }}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  onClick={() => setActiveTab(tab.key)}
                >
                  {tab.label}
                  {badge && <small>{badge}</small>}
                </button>
              );
            })}
          </nav>
        )}

        <div className="pr-tabpanel" role="tabpanel" key={`${selectedTab}-${highlightNonce}`}>
          {selectedTab === 'story' && (
            <>
              <div className="pr-prose">
                <h4 className="pr-section-label">完整故事</h4>
                {(storyParagraphs.length > 0 ? storyParagraphs : [outline.premise || '规划已生成。']).map((paragraph, index) => (
                  <p key={index} className={index === 0 ? refinedCls : undefined}>{paragraph}</p>
                ))}
              </div>

              {chapters.length > 0 && (
                <div className="pr-sub-section">
                  <div className="pr-sub-head">
                    <h4>开篇章纲预览</h4>
                    <button type="button" onClick={() => setActiveTab('chapters')}>
                      查看全部 {chapters.length} 章 →
                    </button>
                  </div>
                  <table className="pr-table">
                    <tbody>
                      {chapters.slice(0, 3).map((chapter, index) => (
                        <tr key={`${chapter.volume}-${chapter.name}-${index}`}>
                          <td className="num">第 {index + 1} 章</td>
                          <td className="name">{stripChapterNo(chapter.name) || chapter.name}</td>
                          <td>{stripChapterNo(chapter.summary) || chapter.summary}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          {selectedTab === 'chapters' && (
            <div>
              {volumes.map((volume, volumeIndex) => (
                <section className="pr-volume-block" key={`${volume.volume}-${volumeIndex}`}>
                  <div className="pr-volume-head">
                    <h5>{volume.volume}</h5>
                    <span>{volume.chapters.length} 章</span>
                  </div>
                  {volume.goal && <p className="pr-volume-goal">{volume.goal}</p>}
                  <table className="pr-table">
                    <thead>
                      <tr>
                        <th>章号</th>
                        <th>章名</th>
                        <th>核心事件与冲突</th>
                        {onUpdateOutline && <th aria-label="操作" />}
                      </tr>
                    </thead>
                    <tbody>
                      {volume.chapters.map((chapter, chapterIndex) => {
                        const chKey = `${volumeIndex}:${chapterIndex}`;
                        const editingChapter = editingChapterKey === chKey;
                        if (editingChapter) {
                          return (
                            <tr key={chKey}>
                              <td className="num">第 {chapterIndex + 1} 章</td>
                              <td colSpan={onUpdateOutline ? 3 : 2}>
                                <div className="pr-inline-form" style={{ marginTop: 0 }}>
                                  <label>
                                    章名
                                    <input
                                      type="text"
                                      value={chapNameDraft}
                                      onChange={(e) => setChapNameDraft(e.target.value)}
                                      aria-label={`第${chapterIndex + 1}章章名`}
                                      placeholder="章名"
                                    />
                                  </label>
                                  <label>
                                    本章剧情摘要
                                    <textarea
                                      rows={2}
                                      value={chapSummaryDraft}
                                      onChange={(e) => setChapSummaryDraft(e.target.value)}
                                      aria-label={`第${chapterIndex + 1}章摘要`}
                                      placeholder="本章剧情摘要"
                                    />
                                  </label>
                                  <div className="pr-inline-actions">
                                    <button type="button" className="pr-btn-soft" onClick={() => setEditingChapterKey(null)}>
                                      <X size={12} /> 取消
                                    </button>
                                    <button type="button" className="pr-btn-solid" onClick={() => saveChapterEdit(volumeIndex, chapterIndex)}>
                                      <Check size={12} /> 保存章节
                                    </button>
                                  </div>
                                </div>
                              </td>
                            </tr>
                          );
                        }
                        return (
                          <tr key={`${chapter.name}-${chapterIndex}`}>
                            <td className="num">第 {chapterIndex + 1} 章</td>
                            <td className="name">{stripChapterNo(chapter.name) || chapter.name}</td>
                            <td>{stripChapterNo(chapter.summary) || chapter.summary}</td>
                            {onUpdateOutline && (
                              <td className="act">
                                <button
                                  type="button"
                                  aria-label={`编辑第${chapterIndex + 1}章`}
                                  onClick={() => openChapterEditor(volumeIndex, chapterIndex, chapter.name, chapter.summary)}
                                >
                                  修改
                                </button>
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </section>
              ))}
            </div>
          )}

          {selectedTab === 'cast' && (
            <div className="pr-cast-grid">
              {allCastEntries.map((person) => renderCastRow(person))}
              {agents.map((agent) => (
                <article className="pr-cast-row" key={`agent-${agent.name}`}>
                  <span className="pr-cast-av" aria-hidden="true">{initialOf(agent.name || '')}</span>
                  <div className="min-w-0">
                    <b>{agent.name || '情绪代理人'}</b>
                    <small>情绪反馈</small>
                    {agent.feedback && <p>{agent.feedback}</p>}
                    {agent.habit && <p>习惯：{agent.habit}</p>}
                  </div>
                </article>
              ))}
            </div>
          )}

          {selectedTab === 'foreshadow' && (
            <ul className="pr-fs-list">
              {foreshadows.map((item, index) => (
                <li key={`${item.seed}-${index}`}>
                  <span className="pr-fs-span">第 {item.setup_chapter ?? '?'}→{item.payoff_chapter ?? '?'} 章</span>
                  <div className="min-w-0">
                    <b>{item.seed}</b>
                    {item.payoff && <p>{item.payoff}</p>}
                  </div>
                </li>
              ))}
            </ul>
          )}

          {selectedTab === 'bible' && (
            <div className="pr-bible-grid">
              <div className="pr-bible-col">
                <h5>{protagonist?.name ? `主角 · ${protagonist.name}` : '主角档案'}</h5>
                <dl className="pr-bible-dl">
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
              </div>
              <div className="pr-bible-col">
                <h5>世界与冲突</h5>
                {bible?.core_conflict && <p className="pr-prose" style={{ margin: 0, fontSize: 14, lineHeight: 1.75 }}>{bible.core_conflict}</p>}
                {rules.length > 0 && (
                  <ul className="pr-rules-list">{rules.map((rule) => <li key={rule}>{rule}</li>)}</ul>
                )}
              </div>
            </div>
          )}

          {(selectedTab === 'dna' || selectedTab === 'beats') && materialDocs[selectedTab] && (
            <div className="pr-materials-doc chat-markdown">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{materialDocs[selectedTab]}</ReactMarkdown>
            </div>
          )}
        </div>

        {bottomSlot}
      </section>
    </div>
  );
}
