/**
 * 全书规划结果：先回答“写什么”，再让作者按需展开完整资料。
 *
 * 首屏保留核心故事、章节推进和代表人物；故事圣经、完整人物卡、
 * 卷章大纲、伏笔账本放进同一份完整规划，避免一进页面就被长列表淹没。
 */
import { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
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
}: {
  outline: WizardOutline;
  meta?: PlanMeta;
  /** 角色DNA / 情绪节拍表正文：有内容才在「完整规划」里出现对应 tab。 */
  materials?: PlanMaterials | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<PlanTab>('story');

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

  const castCards = [
    ...(protagonist?.name ? [{
      name: protagonist.name,
      role: '主角',
      description: protagonist.desire || protagonist.motivation || protagonist.drive || protagonist.personality,
      fear: protagonist.fear,
      speech: protagonist.speech,
    }] : []),
    ...cast.map((person) => ({
      name: person.name || '未命名角色',
      role: person.role || '关键角色',
      description: person.function || person.desire || person.drive,
      fear: person.fear,
      speech: person.speech,
    })),
  ].slice(0, 3);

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
    if (key === 'cast') return castCards.length > 0 || agents.length > 0;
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

  const renderCastCard = (person: typeof castCards[number], detailed = false) => (
    <article className="hwz-cast-card" key={`${person.name}-${person.role}`}>
      <span className="avatar" aria-hidden="true">{initialOf(person.name)}</span>
      <div className="body">
        <div className="name">{person.name}</div>
        <div className="role">{person.role}</div>
        {person.description && <p>{person.description}</p>}
        {detailed && person.fear && <p>恐惧：{person.fear}</p>}
        {detailed && person.speech && <p>说话：{person.speech}</p>}
      </div>
    </article>
  );

  return (
    <div className={`hwz-plan-result${expanded ? ' is-expanded' : ''}`}>
      <section className="hwz-plan-promise">
        <span className="eyebrow">这本书讲什么</span>
        <h3>{outline.title}</h3>
        {fullStoryParagraphs.length === 0 && (
          <p>{outline.premise || '规划已生成。'}</p>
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
              <p>先认识推动这本书的三个人。</p>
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
              <p>资料都在这里，不会因为首屏精简而丢失。</p>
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
                {[
                  ...(protagonist?.name ? [{
                    name: protagonist.name,
                    role: '主角',
                    description: protagonist.desire || protagonist.motivation || protagonist.personality,
                    fear: protagonist.fear,
                    speech: protagonist.speech,
                  }] : []),
                  ...cast.map((person) => ({
                    name: person.name || '未命名角色',
                    role: person.role || '关键角色',
                    description: person.function || person.desire || person.drive,
                    fear: person.fear,
                    speech: person.speech,
                  })),
                ].map((person) => renderCastCard(person, true))}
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
                      {volume.chapters.map((chapter, chapterIndex) => (
                        <li key={`${chapter.name}-${chapterIndex}`}>
                          <span>{chapterIndex + 1}</span>
                          <div><b>{chapter.name}</b><p>{chapter.summary}</p></div>
                        </li>
                      ))}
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
