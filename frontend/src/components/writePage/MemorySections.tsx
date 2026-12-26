import { useState, type ReactNode } from 'react';
import {
  ArrowUpRight,
  BookOpen,
  ChevronDown,
  ChevronRight,
  LocateFixed,
  Pencil,
  type LucideIcon,
} from 'lucide-react';
import type { CurrentCharacter, PendingForeshadowing } from '../../lib/api/writingContext';
import ChapterAffectTags from './ChapterAffectTags';
import MemoryProof from './MemoryProof';

export function MemoryGroup({
  icon: Icon,
  title,
  count,
  children,
}: {
  icon: LucideIcon;
  title: string;
  count: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(true);
  return (
    <section className="mem-group">
      <h3>
        <button type="button" className="mem-flex mem-head" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon size={16} />
          <strong>{title}</strong>
          <small>{count}</small>
          <ChevronDown className="mem-push" size={15} />
        </button>
      </h3>
      <div hidden={!open}>{children}</div>
    </section>
  );
}

export function MemoryPerson({
  character,
  onLocate,
  onSnapshot,
  onCorrect,
}: {
  character: CurrentCharacter;
  onLocate?: (text: string) => void;
  onSnapshot: () => void;
  onCorrect: () => void;
}) {
  const [open, setOpen] = useState(false);
  const name = character.display_name || character.name;
  const role = character.role_tag;
  const local = character.is_local_unresolved;
  const summary = character.display_summary || character.summary;
  return (
    <div className="mem-person">
      <div className="mem-flex">
        <button type="button" className="mem-name mem-flex" aria-expanded={open} onClick={() => setOpen(!open)}>
          <b>{name}</b>
          {role && role !== '角色' && <span>{role}</span>}
          <ChevronRight size={13} />
        </button>
        {character.author_observation_corrected && <small>已纠正</small>}
        <button
          type="button"
          className="mem-icon mem-push"
          aria-label={`纠正${name}的本章记忆`}
          title="纠正本章记忆"
          onClick={onCorrect}
        >
          <Pencil size={13} />
        </button>
      </div>
      {summary && <p>{summary}</p>}
      <ChapterAffectTags character={character} onLocate={onLocate} showDetails={open} />
      {open && (
        <div className="mem-bio">
          {local ? (
            <>
              {character.local_evidence && (
                <MemoryProof label="本章称呼" text={character.local_evidence} onLocate={onLocate} />
              )}
              {!!character.local_aliases?.length && <p>本章称呼补充：{character.local_aliases.join('、')}</p>}
              <p>身份尚未确认，同称呼不代表其他章节的同一个人。</p>
            </>
          ) : (
            <div className="mem-flex">
              {onLocate && (
                <button type="button" className="mem-flex" onClick={() => onLocate(name)}>
                  <LocateFixed size={13} />
                  首次提及
                </button>
              )}
              <button type="button" className="mem-flex" onClick={onSnapshot}>
                <BookOpen size={13} />
                查看人物档案
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function MemoryClue({
  item,
  chapterNumber,
  onGoChapter,
  onCorrect,
}: {
  item: PendingForeshadowing;
  chapterNumber?: number | null;
  onGoChapter?: (chapter: number) => void;
  onCorrect: () => void;
}) {
  const [open, setOpen] = useState(false);
  const first = item.appeared_chapter;
  const age = item.age_chapters;
  const known = first != null && first > 0;
  const origin = known
    ? first === chapterNumber
      ? '本章埋下'
      : `第 ${first} 章`
    : age == null
      ? '章次未记录'
      : age === 0
        ? '本章埋下'
        : `${age} 章前`;
  const summary = item.summary?.replace(/^第\s*(\d+)\s*章埋下[：:]\s*/, (prefix, value) =>
    Number(value) === first ? '' : prefix,
  );
  return (
    <div className="mem-clue">
      <button type="button" className="mem-flex mem-clue-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="mem-dot" />
        <b>{item.name}</b>
        <small className="mem-push">{origin}</small>
        <ChevronDown size={14} />
      </button>
      {open && (
        <div className="mem-clue-detail">
          {summary && <p>{summary}</p>}
          <div className="mem-flex">
            {known && chapterNumber != null && first < chapterNumber && onGoChapter && (
              <button type="button" className="mem-flex" onClick={() => onGoChapter(first)}>
                回看第 {first} 章<ArrowUpRight size={13} />
              </button>
            )}
            {item.uuid && (
              <button type="button" className="mem-flex" onClick={onCorrect}>
                <Pencil size={12} />
                纠正伏笔
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
