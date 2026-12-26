import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import MemoryProof from './MemoryProof';
import type { CurrentCharacter, CharacterObservation } from '../../lib/api/writingContext';

export default function ChapterAffectTags({
  character,
  onLocate,
  showDetails = true,
}: {
  character: CurrentCharacter;
  onLocate?: (text: string) => void;
  showDetails?: boolean;
}) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const emotion = character.emotions?.at(-1);
  const attitudes = new Map<string, CharacterObservation>();
  for (const observation of character.attitudes || []) {
    if (observation.target) attitudes.set(observation.target, observation);
  }
  const entries = [
    ...(emotion ? [{ key: 'emotion', prefix: '本章情绪', observation: emotion }] : []),
    ...Array.from(attitudes.entries()).map(([target, observation]) => ({
      key: `attitude-${target}`,
      prefix: `对${target}`,
      observation,
    })),
  ];
  const selected = entries.find((entry) => entry.key === expanded);

  return (
    <>
      {entries.length > 0 && (
        <div className="mem-flex mem-tags">
          {entries.map(({ key, prefix, observation }) => (
            <button
              key={key}
              type="button"
              className="mem-flex"
              aria-label={`${character.name} ${prefix}：${observation.label}，${observation.basis === 'author' ? '查看作者说明' : '查看原句'}`}
              aria-expanded={expanded === key}
              onClick={() => setExpanded((current) => (current === key ? null : key))}
            >
              {observation.target ? prefix + ' · ' : ''}
              {observation.label}
              {observation.basis !== 'explicit' && (
                <small>{observation.basis === 'author' ? '作者纠正' : '推断'}</small>
              )}
              <ChevronDown size={11} />
            </button>
          ))}
        </div>
      )}
      {character.observations_review_needed && <p>{entries.length ? '部分标签待复核' : '本章情绪／态度待复核'}</p>}
      {selected &&
        (selected.observation.basis === 'author' ? (
          <MemoryProof label="作者纠正" text={selected.observation.author_note || '作者为本章确认的标签。'} />
        ) : (
          <MemoryProof
            label={selected.observation.basis === 'explicit' ? '原文依据' : '推断依据'}
            text={selected.observation.evidence}
            onLocate={onLocate}
          />
        ))}
      {showDetails && (
        <>
          {!entries.length && !character.observations_review_needed && (
            <p>{character.observations_known ? '本章暂无可用情绪／态度标签' : '本章情绪／态度尚未记录'}</p>
          )}
          {(character.emotions?.length ?? 0) > 1 && (
            <p>情绪变化 · {character.emotions?.map((t) => t.label).join(' → ')}</p>
          )}
          {!!character.profile_tags?.length && <p>设定标签：{character.profile_tags.join(' · ')}</p>}
          {!!character.author_settings?.length && <p>作者固定设定：{character.author_settings.join('；')}</p>}
          {character.author_observation_notes?.map((note, index) => (
            <p key={index}>{note}</p>
          ))}
        </>
      )}
    </>
  );
}
