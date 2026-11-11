/** 拍板页「规划参数条」：七项参数内联组件（Popover 制，严禁全屏弹窗）。
 *
 * 方案B 核心原则：所有参数均为系统推荐值（点开可看推荐理由），拍板前可微调。
 * 改参数不影响已拍板的设定（参数只影响全书规划的生成方向）。
 */
import { useEffect, useRef, useState } from 'react';
import { ChevronDown, RotateCcw } from 'lucide-react';
import {
  AUDIENCES,
  GENRES,
  PLATFORMS,
  chapterPlanSummary,
  recommendChapterPlan,
  withManual,
  type BenchmarkVolume,
  type ManualField,
  type PlanParams,
  type PlanType,
} from '../../lib/api/planParams';
import type { WritingPack } from '../../lib/api/writingPacks';
import { VIEWPOINTS } from '../homePage/genWizard/constants';

const PLAN_TYPES: PlanType[] = ['短篇', '长篇', '短剧'];

interface Props {
  params: PlanParams;
  benchmark?: BenchmarkVolume;
  /** 可选文风包（父级统一拉取：推荐值也在父级算，避免参数条自己改 params 触发重生成） */
  stylePacks?: WritingPack[];
  onChange: (next: PlanParams) => void;
}

export default function PlanParamsBar({ params, benchmark, stylePacks = [], onChange }: Props) {
  const [open, setOpen] = useState<ManualField | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  // 点击外部关闭 Popover
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(null);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  const toggle = (f: ManualField) => setOpen((v) => (v === f ? null : f));

  // 云端恢复的旧快照可能没有 manualFields 字段——缺省空数组，别让恢复路径崩掉
  const manualFields = params.manualFields ?? [];

  const manualTag = (f: ManualField) =>
    manualFields.includes(f) ? <em className="mk-plan-manual">· 已手动调整</em> : null;

  const setField = (f: ManualField, value: PlanParams[ManualField]) => {
    onChange(withManual(params, f, value));
  };

  const setChapterPlan = (patch: Partial<{ chapters: number; wordsPerChapter: number }>) => {
    const chapterPlan = { ...params.chapterPlan, ...patch };
    onChange(withManual(params, 'chapterPlan', chapterPlan));
  };

  const activeStyle =
    stylePacks.find((p) => p.id === params.stylePackId) ??
    stylePacks.find((p) => p.name === params.style);

  /** 选文风：名字进 gen-outline 提示词，id 进 apply-outline 落 story.style_constraint。 */
  const setStyle = (pack: WritingPack | null) => {
    const manualFields: ManualField[] = params.manualFields.includes('style')
      ? params.manualFields
      : [...params.manualFields, 'style'];
    onChange({
      ...params,
      style: pack?.name ?? '',
      stylePackId: pack?.id ?? '',
      manualFields,
      autoDetected: false,
    });
    setOpen(null);
  };

  const resetChapterPlan = () => {
    onChange(
      withManual(params, 'chapterPlan', recommendChapterPlan(benchmark, params.platform, params.genre, params.type)),
    );
  };

  const switchType = (t: PlanType) => {
    // 类型切换：章节规划联动重置为该类型推荐值
    const chapterPlan = recommendChapterPlan(benchmark, params.platform, params.genre, t);
    const manual = new Set<ManualField>(manualFields);
    manual.add('type');
    if (!manualFields.includes('chapterPlan')) manual.add('chapterPlan');
    onChange({ ...params, type: t, chapterPlan, manualFields: [...manual], autoDetected: false });
    setOpen(null);
  };

  const chips = (options: string[], current: string, onPick: (v: string) => void) => (
    <div className="mk-plan-pop" role="dialog" aria-label="选择参数">
      <div className="mk-plan-pop-t">选择参数</div>
      <div className="mk-plan-chips">
        {options.map((o) => (
          <button
            key={o}
            className={`mk-plan-chip${o === current ? ' on' : ''}`}
            onClick={() => { onPick(o); setOpen(null); }}
          >
            {o}
          </button>
        ))}
      </div>
    </div>
  );

  return (
    <div className="mk-plan" ref={rootRef}>
      <span className="mk-plan-tag">改版新增</span>
      <div className="mk-plan-head">
        <span className="mk-plan-t">规划参数</span>
        <span className="mk-plan-d">
          每项均为系统推荐值（点开可看推荐理由），拍板前可微调 —— 改参数不影响已拍板的设定
        </span>
      </div>
      <div className="mk-plan-row">
        {/* 作品类型 */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('type')}>
            <span className="k">作品类型</span>
            <span className="v">{params.type}</span>
            <span className="caret">▼</span>
          </button>
          {manualTag('type')}
          {open === 'type' && (
            <div className="mk-plan-pop" role="dialog" aria-label="选择作品类型">
              <div className="mk-plan-pop-t">选择作品类型（短剧请从工作台创建）</div>
              <div className="mk-plan-chips">
                {PLAN_TYPES.map((t) => (
                  <button
                    key={t}
                    className={`mk-plan-chip${t === params.type ? ' on' : ''}`}
                    disabled={t === '短剧'}
                    title={t === '短剧' ? '短剧请从工作台「从零建书」创建' : undefined}
                    onClick={() => switchType(t)}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* 章节规划 */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('chapterPlan')}>
            <span className="k">章节规划</span>
            <span className="v">
              {params.type === '短剧'
                ? `${params.chapterPlan.chapters} 集 × ${params.chapterPlan.wordsPerChapter}字`
                : `${params.chapterPlan.chapters} 章 × ${params.chapterPlan.wordsPerChapter}字`}
            </span>
            <span className="caret">▼</span>
          </button>
          {manualTag('chapterPlan')}
          {open === 'chapterPlan' && (
            <div className="mk-plan-pop mk-plan-pop-wide" role="dialog" aria-label="章节规划">
              <div className="mk-plan-reason">{params.chapterPlan.reason}</div>
              <div className="mk-plan-inputs">
                <label>
                  <span>{params.type === '短剧' ? '集数' : '章节数'}</span>
                  <input
                    type="number"
                    min={10}
                    max={params.type === '短剧' ? 500 : 2000}
                    value={params.chapterPlan.chapters}
                    onChange={(e) => setChapterPlan({ chapters: Math.max(10, Number(e.target.value) || 10) })}
                  />
                </label>
                <label>
                  <span>{params.type === '短剧' ? '每集字数' : '每章字数'}</span>
                  <input
                    type="number"
                    min={300}
                    max={6000}
                    step={100}
                    value={params.chapterPlan.wordsPerChapter}
                    onChange={(e) => setChapterPlan({ wordsPerChapter: Math.max(300, Number(e.target.value) || 300) })}
                  />
                </label>
              </div>
              <div className="mk-plan-calc">{chapterPlanSummary(params.chapterPlan, params.type)}</div>
              <button className="mk-plan-reset" onClick={() => { resetChapterPlan(); }}>
                <RotateCcw size={12} /> 恢复系统推荐
              </button>
            </div>
          )}
        </div>

        {/* 平台 / 赛道 */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('platform')}>
            <span className="k">平台 / 赛道</span>
            <span className="v">{params.platform}</span>
            <ChevronDown size={12} className="caret" />
          </button>
          {manualTag('platform')}
          {open === 'platform' && chips(PLATFORMS, params.platform, (v) => setField('platform', v))}
        </div>

        {/* 题材 */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('genre')}>
            <span className="k">题材</span>
            <span className="v">{params.genre}</span>
            <ChevronDown size={12} className="caret" />
          </button>
          {manualTag('genre')}
          {open === 'genre' && chips(GENRES, params.genre, (v) => setField('genre', v))}
        </div>

        {/* 读者 */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('audience')}>
            <span className="k">读者</span>
            <span className="v">{params.audience}</span>
            <ChevronDown size={12} className="caret" />
          </button>
          {manualTag('audience')}
          {open === 'audience' && chips(AUDIENCES, params.audience, (v) => setField('audience', v))}
        </div>

        {/* 文风：与一句话建书同一批写作包；空 = 不指定（大纲按题材自由发挥） */}
        {stylePacks.length > 0 && (
          <div className="mk-plan-item">
            <button className="mk-plan-btn" onClick={() => toggle('style')}>
              <span className="k">文风</span>
              <span className="v">{params.style || '不指定'}</span>
              <ChevronDown size={12} className="caret" />
            </button>
            {manualTag('style')}
            {open === 'style' && (
              <div className="mk-plan-pop mk-plan-pop-wide mk-plan-pop-right" role="dialog" aria-label="选择文风">
                <div className="mk-plan-pop-t">
                  选择文风（{stylePacks.length} 个写作包 · 选中后进大纲提示词，并落成写章规则）
                </div>
                <div className="mk-plan-chips mk-plan-chips-scroll">
                  <button
                    className={`mk-plan-chip${!params.style ? ' on' : ''}`}
                    onClick={() => setStyle(null)}
                  >
                    不指定
                  </button>
                  {stylePacks.map((pack) => (
                    <button
                      key={pack.id}
                      className={`mk-plan-chip${params.style === pack.name ? ' on' : ''}`}
                      title={pack.desc}
                      onClick={() => setStyle(pack)}
                    >
                      {pack.name}
                    </button>
                  ))}
                </div>
                {activeStyle?.desc && (
                  <div className="mk-plan-reason" style={{ marginTop: 9, marginBottom: 0 }}>
                    {activeStyle.desc}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* 视角：落 story.perspective，章契约按它查 POV */}
        <div className="mk-plan-item">
          <button className="mk-plan-btn" onClick={() => toggle('viewpoint')}>
            <span className="k">视角</span>
            <span className="v">{params.viewpoint}</span>
            <ChevronDown size={12} className="caret" />
          </button>
          {manualTag('viewpoint')}
          {open === 'viewpoint' && chips(VIEWPOINTS, params.viewpoint, (v) => setField('viewpoint', v))}
        </div>
      </div>
      <div className="mk-plan-foot">
        参数只影响全书规划的生成方向；切到别的候选时，参数保持不变。
        「章节规划」= 章节数 × 每章字数，由对标体量与平台惯例推算，直接决定作品大纲的卷章切分与更新节奏。
        「文风」与一句话建书共用同一批写作包：名字进大纲提示词，id 落成作品写章规则。
        「视角」落成作品叙事视角，写作时按它检查每章的 POV 是否漂移。
      </div>
    </div>
  );
}
