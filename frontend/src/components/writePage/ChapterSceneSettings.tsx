import { useState } from 'react';
import type { WritingContext } from '../../lib/api/writingContext';

export default function ChapterSceneSettings({ setting }: { setting: WritingContext['chapter_setting'] }) {
  const [selected, setSelected] = useState<number | null>(null);
  const scenes = setting?.scenes || [];
  const index = selected === null ? Math.max(0, scenes.length - 1) : Math.min(selected, scenes.length - 1);
  const scene = scenes[index];
  const values = scene || setting;

  return (
    <>
      {scenes.length > 1 && <label className="wp2-memory-source wp2-scene-choice">
        场景记录
        <select aria-label="选择场景记录" value={index} onChange={(event) => setSelected(Number(event.target.value))}>
          {scenes.map((entry, i) => <option key={i} value={i}>片段 {i + 1} · {entry.location || '地点待核对'}</option>)}
        </select>
      </label>}
      <div className="wp2-memory-row"><span className="wp2-memory-tag setting">时间</span><span className="wp2-memory-copy">{values?.time || (setting?.source === 'unsynced' ? '本章时间与环境记录待同步。' : '本片段暂无明确时间。')}</span></div>
      {values?.location && <div className="wp2-memory-row"><span className="wp2-memory-tag setting">地点</span><span className="wp2-memory-copy">{values.location}</span></div>}
      <div className="wp2-memory-row"><span className="wp2-memory-tag setting">环境</span><span className="wp2-memory-copy">{values?.environment || (scene ? '本片段暂无环境记录。' : '本章暂无环境记录。')}</span></div>
      {scene && <details className="wp2-memory-source wp2-scene-proof">
        <summary>查看本片段原句</summary>
        {(['time', 'location', 'environment'] as const).map((field) => scene[`${field}_evidence`] ?
          <p key={field}>{field === 'time' ? '时间' : field === 'location' ? '地点' : '环境'}：{scene[`${field}_evidence`]}</p> : null)}
      </details>}
      {(values?.time || values?.environment) && <p className="wp2-memory-source">本章正文线索 · 识别结果待核对</p>}
    </>
  );
}
