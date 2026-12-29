import { useEffect, useId, useRef, useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  GitBranch,
  ListOrdered,
  Pencil,
  Plus,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import { useAssistantStore } from './assistantStore';
import { useChapterPlan } from './chapterPlanStore';
import StageSkillsModal from './StageSkillsModal';
import { SHORT_OUTLINE_TAGS, type ShortOutlineItem } from '../../lib/api/chapterV2';
import './chapter-plan.css';

type Target = { storyId: number; chapterNumber: number };
function usePlan({ storyId, chapterNumber }: Target) {
  const revision = useAssistantStore((s) => s.blueprintRevision + ':' + s.session.graphRefreshKey);
  return useChapterPlan(storyId, chapterNumber, revision);
}

export function ChapterPlanButton(props: Target) {
  const { entry } = usePlan(props);
  const [open, setOpen] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const count = entry.items.length;
  function close() {
    setOpen(false);
    btn.current?.focus();
  }
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (!btn.current?.contains(e.target as Node) && !panel.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape, true);
    };
  }, [open]);
  return (
    <>
      <button
        type="button"
        ref={btn}
        className="plan-toggle"
        title={'第 ' + props.chapterNumber + ' 章 · 本章细纲'}
        aria-label={'本章细纲' + (count ? '，' + count + ' 条' : '')}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        <ListOrdered size={15} />
        细纲{count > 0 && <span>{count}</span>}
      </button>
      {open && (
        <div id={id} ref={panel} className="plan-popup">
          <ChapterPlanCard {...props} compact onClose={close} />
        </div>
      )}
    </>
  );
}

export function EmptyChapterPlan({
  onBatch,
  disabled,
  ...props
}: Target & { onBatch?: () => void; disabled: boolean }) {
  const { entry, read } = usePlan(props);
  const request = useAssistantStore((s) => s.requestShortOutline);
  const draft = useAssistantStore((s) => s.actions.onPreviewDraft);
  const { storyId, chapterNumber: n } = props;
  const count = entry.items.length;
  return (
    <div className="plan-empty">
      <img src="/icons/lazily-panda-brown-full.png" alt="" />
      <h2>这一章还没有正文</h2>
      {entry.error && !entry.revision ? (
        <p role="alert">
          {entry.error}{' '}
          <button type="button" onClick={read}>
            重新加载
          </button>
        </p>
      ) : (
        <p>
          {entry.stale?.length ? '旧细纲与当前章纲尚未核对。可在细纲中核对旧稿，直接生成将重新规划。' :
            count ? '已准备好 ' + count + ' 条细纲，可编辑后再写。' : '直接开写时，懒懒会先在后台安排本章情节。'}
        </p>
      )}
      <button
        type="button"
        className="plan-primary"
        disabled={disabled || !!entry.busy || !draft || !entry.revision}
        onClick={() => draft?.(storyId, n)}
      >
        <Wand2 size={16} />
        {count ? '按细纲生成本章' : '直接生成本章'}
      </button>
      <div>
        <button type="button" disabled={disabled} onClick={() => request(storyId, n, 'generate')}>
          <ListOrdered size={14} />
          先看细纲
        </button>
        <button type="button" disabled={disabled} onClick={() => request(storyId, n, 'branches')}>
          <GitBranch size={14} />
          推演走向
        </button>
        {n === 1 && onBatch && (
          <button type="button" onClick={onBatch} disabled={disabled}>
            连写前 3 章
          </button>
        )}
      </div>
    </div>
  );
}

function newItem(): ShortOutlineItem {
  return { id: 'so-' + Date.now(), tag: '行动转折', text: '' };
}

export function ChapterPlanCard({
  compact = false,
  onClose,
  ...props
}: Target & { compact?: boolean; onClose?: () => void }) {
  const { storyId, chapterNumber: n } = props;
  const { entry, guidance, patch, read, save, generate, branch } = usePlan(props);
  const { items, edit, busy, error, branches } = entry;
  const [skills, setSkills] = useState(false);
  const [confirmReplace, setConfirmReplace] = useState(false);
  const request = useAssistantStore((s) => s.planRequest);
  const openDesk = useAssistantStore((s) => s.requestShortOutline);
  const actions = useAssistantStore((s) => s.actions);
  const session = useAssistantStore((s) => s.session);
  const active = session.storyId === storyId && session.currentChapterNumber === n;
  const ready = entry.revision !== undefined;
  useEffect(() => {
    if (
      compact ||
      !request ||
      request.storyId !== storyId ||
      request.chapterNumber !== n ||
      busy ||
      (!ready && !error)
    )
      return;
    if (useAssistantStore.getState().planRequest !== request) return;
    useAssistantStore.getState().clearPlanRequest();
    if (error || edit) return;
    if (request.action === 'branches') void branch();
    if (request.action === 'generate' && !items.length) void generate();
  }, [compact, request, storyId, n, busy, ready, error, edit, items.length, branch, generate]);

  function move(i: number, j: number) {
    if (!edit) return;
    const next = edit.slice();
    [next[i], next[j]] = [next[j], next[i]];
    patch({ edit: next });
  }
  function update(i: number, changes: Partial<ShortOutlineItem>) {
    patch({ edit: edit?.map((v, index) => (index === i ? { ...v, ...changes } : v)) });
  }
  return (
    <section className="chapter-plan" aria-label={'第 ' + n + ' 章细纲'} aria-busy={!!busy}>
      <div className="plan-line">
        <div>
          <ListOrdered size={15} />
          <strong>{compact ? '第 ' + n + ' 章细纲' : '本章细纲'}</strong>
          <small>{(edit ?? items).length} 条</small>
        </div>
        <div>
          {ready && !branches && (
            <button
              type="button"
              disabled={!!busy}
              onClick={() =>
                patch({ edit: edit ? undefined : items.length ? items.slice() : [newItem()], error: undefined })
              }
            >
              {edit ? (
                '取消'
              ) : (
                <>
                  <Pencil size={13} />
                  {items.length ? '编辑' : '手动添加'}
                </>
              )}
            </button>
          )}
          {compact && (
            <button type="button" aria-label="收起细纲" onClick={onClose}>
              <X size={16} />
            </button>
          )}
        </div>
      </div>
      {error && (
        <p role="alert">
          {error}{' '}
          {!ready ? (
            <button type="button" onClick={read}>
              重新加载
            </button>
          ) : (
            <button type="button" onClick={() => patch({ error: undefined })}>
              知道了
            </button>
          )}
        </p>
      )}
      {busy && (
        <p role="status">
          正在{busy}
          {busy === '推演' ? '走向' : '细纲'}…
        </p>
      )}
      {ready && (
        <fieldset disabled={!!busy}>
          {!!entry.stale?.length && !edit && !branches && (
            <p role="status">章纲已修改或旧细纲版本未知，请重新生成，或
              <button type="button" onClick={() => patch({ edit: entry.stale, instruction: entry.staleGuidance ?? '' })}>
                核对旧细纲
              </button>
            </p>
          )}
          {edit ? (
            <>
              <div className="plan-editor">
                {edit.map((item, i) => (
                  <div key={item.id}>
                    <span>{i + 1}</span>
                    <div>
                      <textarea
                        aria-label={'第 ' + (i + 1) + ' 条细纲'}
                        value={item.text}
                        rows={2}
                        maxLength={320}
                        placeholder="写下这一步发生的事"
                        onChange={(e) => update(i, { text: e.target.value })}
                      />
                      <div className="plan-line">
                        <select
                          aria-label={'第 ' + (i + 1) + ' 条类型'}
                          value={item.tag}
                          onChange={(e) => update(i, { tag: e.target.value as ShortOutlineItem['tag'] })}
                        >
                          {SHORT_OUTLINE_TAGS.map((tag) => (
                            <option key={tag}>{tag}</option>
                          ))}
                        </select>
                        <div>
                          <button
                            type="button"
                            aria-label="上移"
                            disabled={i === 0}
                            onClick={() => move(i, i - 1)}
                          >
                            <ChevronUp size={15} />
                          </button>
                          <button
                            type="button"
                            aria-label="下移"
                            disabled={i === edit.length - 1}
                            onClick={() => move(i, i + 1)}
                          >
                            <ChevronDown size={15} />
                          </button>
                          <button
                            type="button"
                            aria-label="删除"
                            onClick={() => patch({ edit: edit.filter((_, j) => j !== i) })}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              <div className="plan-line plan-end">
                <button
                  type="button"
                  disabled={edit.length >= 6}
                  onClick={() => patch({ edit: [...edit, newItem()] })}
                >
                  <Plus size={14} />
                  添加一条 ({edit.length}/6)
                </button>
                <button type="button" className="plan-primary" onClick={() => save(edit)}>
                  <Check size={14} />
                  完成编辑
                </button>
              </div>
            </>
          ) : branches ? (
            <div className="plan-branches">
              <div className="plan-line">
                <button type="button" onClick={branch}>
                  换一批
                </button>
                <button type="button" onClick={() => patch({ branches: undefined, error: undefined })}>
                  返回细纲
                </button>
              </div>
              {branches.map((b) => (
                <article key={b.id}>
                  <strong>{b.label}</strong>
                  <p>{b.summary}</p>
                  {b.twist && <p>转折 · {b.twist}</p>}
                  {b.ending_hook && <p>章末 · {b.ending_hook}</p>}
                  {b.risk && <p>风险 · {b.risk}</p>}
                  <button
                    type="button"
                    disabled={!b.bullets?.length}
                    onClick={() => patch({ edit: b.bullets.slice(0, 6), branches: undefined })}
                  >
                    采用此走向
                  </button>
                </article>
              ))}
            </div>
          ) : (
            <>
              {items.length ? (
                <ol>
                  {items.map((item, i) => (
                    <li key={item.id}>
                      <span>{i + 1}</span>
                      <div>{item.text}</div>
                    </li>
                  ))}
                </ol>
              ) : (
                !busy && <p>还没安排本章。可以手动添加，也可以让懒懒先拟一份细纲。</p>
              )}
              <div className="plan-line plan-end">
                {compact ? (
                  <button
                    type="button"
                    onClick={() => {
                      onClose?.();
                      openDesk(storyId, n);
                    }}
                  >
                    <ArrowUpRight size={14} />
                    去大纲编辑
                  </button>
                ) : (
                  <button type="button" onClick={branch}>
                    <GitBranch size={14} />
                    推演走向
                  </button>
                )}
                {!items.length ? (
                  <button type="button" className="plan-primary" onClick={generate}>
                    生成细纲
                  </button>
                ) : (
                  active &&
                  actions.onPreviewDraft && (
                    <button
                      type="button"
                      className="plan-primary"
                      onClick={() => {
                        if (actions.onPreviewDraft?.(storyId, n)) onClose?.();
                      }}
                    >
                      {session.hasText ? '预览重写' : '按细纲写作'}
                      <ArrowRight size={14} />
                    </button>
                  )
                )}
              </div>
            </>
          )}
          {!compact && !branches && (
            <details className="plan-settings">
              <summary>本章要求与写作设置</summary>
              <textarea
                rows={2}
                maxLength={800}
                aria-label="本章补充要求"
                placeholder="例如，结尾留在对方推门那一刻"
                value={guidance}
                onChange={(e) => patch({ instruction: e.target.value })}
              />
              <div className="plan-line">
                <div>
                  {actions.onOpenCharacters && (
                    <button
                      type="button"
                      onClick={() => {
                        onClose?.();
                        actions.onOpenCharacters?.();
                      }}
                    >
                      角色声线
                    </button>
                  )}
                  <button type="button" onClick={() => setSkills(true)}>
                    技能
                  </button>
                  {items.length > 0 && !edit && (
                    <button type="button" onClick={() => setConfirmReplace(true)}>
                      重新生成细纲
                    </button>
                  )}
                </div>
                {!edit && entry.instruction !== undefined && (
                  <button type="button" onClick={() => save(items)}>
                    保存要求
                  </button>
                )}
              </div>
              {confirmReplace && !edit && (
                <div className="plan-line">
                  <span>重新生成会替换现有细纲，正文不变。</span>
                  <div>
                    <button type="button" onClick={() => setConfirmReplace(false)}>
                      保留原细纲
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setConfirmReplace(false);
                        void generate();
                      }}
                    >
                      确认重新生成
                    </button>
                  </div>
                </div>
              )}
              {entry.upcoming_preview && (
                <details>
                  <summary>防剧透参考</summary>
                  <p>{entry.upcoming_preview}</p>
                </details>
              )}
            </details>
          )}
        </fieldset>
      )}
      {skills && <StageSkillsModal storyId={storyId} onClose={() => setSkills(false)} />}
    </section>
  );
}
