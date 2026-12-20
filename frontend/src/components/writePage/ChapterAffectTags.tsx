import { useState } from 'react';
import type { CurrentCharacter, CharacterObservation } from '../../lib/api/writingContext';

export default function ChapterAffectTags({ character }: { character: CurrentCharacter }) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const emotion = character.emotions?.at(-1);
  const attitudes = new Map<string, CharacterObservation>();
  for (const observation of character.attitudes || []) {
    if (observation.target) attitudes.set(observation.target, observation);
  }
  const entries = [
    ...(emotion ? [{ key: 'emotion', prefix: '本章情绪', observation: emotion }] : []),
    ...Array.from(attitudes.entries()).map(([target, observation]) => ({
      key: `attitude-${target}`, prefix: `对${target}`, observation,
    })),
  ];
  const selected = entries.find((entry) => entry.key === expanded);

  return (
    <div className="wp2-affect-block">
      {entries.length > 0 ? (
        <div className="wp2-affect-tags">
          {entries.map(({ key, prefix, observation }) => (
            <button key={key} type="button" className="wp2-affect-tag"
              aria-label={`${character.name} ${prefix}：${observation.label}，${observation.basis === 'author' ? '查看作者说明' : '查看原句'}`}
              aria-expanded={expanded === key}
              onClick={() => setExpanded((current) => current === key ? null : key)}>
              <span>{prefix}</span><strong>{observation.label}</strong>
              {observation.basis !== 'explicit' && <em>{observation.basis === 'author' ? '作者纠正' : '推断'}</em>}
            </button>
          ))}
        </div>
      ) : <p className="wp2-affect-empty">{character.observations_review_needed ? '本章情绪／态度待复核' : character.observations_known ? '本章暂无可用情绪／态度标签' : '本章情绪／态度尚未记录'}</p>}
      {entries.length > 0 && character.observations_review_needed && <p className="wp2-affect-empty">部分标签待复核</p>}
      {selected && <blockquote className="wp2-affect-proof">
        <small>{selected.observation.basis === 'author' ? '作者纠正' : selected.observation.basis === 'explicit' ? '原文词句' : '行为线索'} · 本章依据</small>
        <p>{selected.observation.basis === 'author'
          ? selected.observation.author_note || '作者为本章确认的标签，不冒充原文引句。'
          : selected.observation.evidence}</p>
      </blockquote>}
      {!!character.profile_tags?.length && <p className="wp2-affect-profile">设定标签：{character.profile_tags.join(' · ')}</p>}
      {!!character.author_settings?.length && <p className="wp2-affect-profile">作者固定设定：{character.author_settings.join('；')}</p>}
      {character.author_observation_notes?.map((note, index) => <p key={index} className="wp2-affect-empty">{note}</p>)}
    </div>
  );
}
