import { useEffect, useRef, useState } from 'react';
import AppModal from '../shared/AppModal';
import { streamV2Draft, type HygieneWarning } from '../../lib/api/chapterV2';
import { errorMessage } from '../../lib/errors';
import { draftPlan, useChapterPlan } from './chapterPlanStore';
import { useAssistantStore } from './assistantStore';

export type DraftTarget = {
  storyId: number;
  chapterNumber: number;
  id: number;
  version: number;
  original: string;
  html: string;
};

export default function PlanDraft({
  target,
  onClose,
  onAdopt,
}: {
  target: DraftTarget;
  onClose: () => void;
  onAdopt: (text: string) => Promise<void>;
}) {
  const { storyId, chapterNumber: n, original } = target;
  const revision = useAssistantStore((s) => s.blueprintRevision + ':' + s.session.graphRefreshKey);
  const { entry, generate } = useChapterPlan(storyId, n, revision);
  const [text, setText] = useState('');
  const [warnings, setWarnings] = useState<HygieneWarning[]>([]);
  const [error, setError] = useState('');
  const [complete, setComplete] = useState(false);
  const [saving, setSaving] = useState(false);
  const planned = useRef(false);
  const rewrite = !!original.trim();
  useEffect(() => {
    if (entry.revision !== revision) return;
    if (!entry.items.length && !entry.busy && !entry.error && entry.revision && !planned.current) {
      planned.current = true;
      void generate();
    }
  }, [entry, generate, revision]);
  // 试读期间即使后台刷新了作品记忆，也沿用点击时的细纲，不重启流。
  const [source, setSource] = useState<ReturnType<typeof draftPlan>>();
  useEffect(() => {
    if (source || entry.revision !== revision || !entry.items.length || entry.busy || entry.error) return;
    try {
      setSource(draftPlan(storyId, n));
    } catch (err) {
      setError(errorMessage(err, '请先确认本章细纲'));
    }
  }, [source, entry, storyId, n, revision]);
  useEffect(() => {
    if (!source) return;
    const controller = new AbortController();
    const { signal } = controller;
    // 仅在本弹窗中接收流，服务端确认完成后才允许采纳。
    void Promise.resolve()
      .then(async () => {
        if (signal.aborted) return;
        const plan = source;
        const result = await streamV2Draft(storyId, n, {
          shortOutline: plan.items,
          planSignature: plan.planSignature,
          guidance: plan.guidance,
          signal,
          onDelta: (delta) => {
            if (!signal.aborted) setText((prev) => prev + delta);
          },
        });
        if (signal.aborted) return;
        setText(result.text);
        setWarnings(result.hygiene);
        setComplete(true);
      })
      .catch((err) => {
        if (!signal.aborted) setError(errorMessage(err, '生成失败，请重试'));
      });
    return () => controller.abort();
  }, [storyId, n, source]);

  async function adopt() {
    if (!complete || saving) return;
    setSaving(true);
    try {
      await onAdopt(text);
      onClose();
    } catch (err) {
      setError(errorMessage(err, '采纳失败，请核对原稿后重试'));
      setSaving(false);
    }
  }
  const failure = error || (!source && entry.error);
  return (
    <AppModal
      title={rewrite ? '预览重写' : '本章试读'}
      size={rewrite ? '5xl' : '3xl'}
      closeDisabled={saving}
      description={'第 ' + n + ' 章 · ' + (rewrite ? '采纳后将替换本章正文。' : '采纳后才会写入正文。')}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="popup-secondary" disabled={saving} onClick={onClose}>
            {complete ? '放弃试读稿' : failure ? '关闭' : source ? '停止生成' : '取消试读'}
          </button>
          <button
            type="button"
            className="plan-primary"
            onClick={adopt}
            disabled={!complete || saving || !!failure}
          >
            {saving ? '正在保存…' : rewrite ? '采纳并替换正文' : '采纳到正文'}
          </button>
        </>
      }
    >
      {failure && (
        <p role="alert" className="plan-error">
          {failure}
        </p>
      )}
      <div className="plan-draft">
        {rewrite && (
          <section>
            <strong>原稿</strong>
            <p>{original}</p>
          </section>
        )}
        <section>
          <strong>试读稿</strong>
          {!complete && !failure && (
            <span role="status">{source ? '正在写作…' : '正在拟定细纲，取消试读后仍会保留细纲。'}</span>
          )}
          <p>{text}</p>
          {warnings.map((w, i) => (
            <div key={i}>{w.message}</div>
          ))}
        </section>
      </div>
    </AppModal>
  );
}
