import { useState } from 'react';
import { ChevronDown, Clock3 } from 'lucide-react';
import type { WritingContext } from '../../lib/api/writingContext';
import MemoryProof from './MemoryProof';

export default function ChapterSceneSettings({
  setting,
  onLocate,
}: {
  setting: WritingContext['chapter_setting'];
  onLocate?: (text: string) => void;
}) {
  const [selected, setSelected] = useState<number | null>(null);
  const [showProof, setShowProof] = useState(false);
  const scenes = setting?.scenes || [];
  const index = Math.min(selected ?? scenes.length - 1, scenes.length - 1);
  const scene = scenes[index];
  const values = scene || setting;
  const evidence = new Map<string, string[]>();
  if (scene) {
    for (const [label, text] of [
      ['时间', scene.time_evidence],
      ['地点', scene.location_evidence],
      ['环境', scene.environment_evidence],
    ]) {
      if (text) evidence.set(text, [...(evidence.get(text) || []), label]);
    }
  }
  if (setting?.source === 'unsynced') return <p>本章时间与环境记录待同步。</p>;
  if (!values?.time && !values?.location && !values?.environment && !scenes.length)
    return <p>本章暂无环境记录。</p>;
  return (
    <div className="mem-scene">
      {scenes.length > 1 && (
        <div className="mem-flex mem-select" role="group" aria-label="场景片段">
          {scenes.map((entry, i) => (
            <button
              type="button"
              key={i}
              aria-pressed={index === i}
              title={entry.location || '地点待核对'}
              onClick={() => {
                setSelected(i);
                setShowProof(false);
              }}
            >
              片段 {i + 1}
            </button>
          ))}
        </div>
      )}
      <div className="mem-flex mem-where">
        <b>{values?.location || '地点未明'}</b>
        <Clock3 size={13} />
        <span>{values?.time || '时间未明'}</span>
        {evidence.size > 0 && (
          <button
            type="button"
            className="mem-push mem-flex"
            aria-expanded={showProof}
            onClick={() => setShowProof(!showProof)}
          >
            原句
            <ChevronDown size={12} />
          </button>
        )}
      </div>
      {values?.environment && <p>{values.environment}</p>}
      {showProof &&
        Array.from(evidence, ([text, labels]) => (
          <MemoryProof label={labels.join('、') + '依据'} key={text} text={text} onLocate={onLocate} />
        ))}
    </div>
  );
}
