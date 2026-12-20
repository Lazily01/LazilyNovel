import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUp } from 'lucide-react';
import { interviewTurnStream, parseSseError } from '../../lib/api';
import type { InterviewOption, InterviewTurnResult } from '../../lib/api';
import './story-interview.css';

/** 阶段中文名：只用于右栏那个小胶囊，不参与任何判断。 */
const STAGE_LABEL: Record<string, string> = {
  idea: '想法',
  protagonist: '主角',
  conflict: '冲突',
  opening: '开头',
  land: '可以落地',
};

/** 阶段条：设计稿的五个站点。只用于展示，不参与任何判断。 */
const STAGE_ORDER = ['idea', 'protagonist', 'conflict', 'opening', 'land'] as const;
const PHASE_LABEL: Record<(typeof STAGE_ORDER)[number], string> = {
  idea: '你的想法',
  protagonist: '主角',
  conflict: '冲突',
  opening: '开头',
  land: '落地',
};

const FIELD_LABEL: Record<string, string> = {
  protagonist: '主角',
  motivation: '动机',
  core_conflict: '核心冲突',
  opening_hook: '开场',
};

/** 从作者原话里取主角人称：他/她。只作为规划硬约束，不替作者改设定。 */
function detectPronoun(text: string): '他' | '她' | '' {
  const cleaned = text
    .replace(/其他/g, '')
    .replace(/他们/g, '')
    .replace(/她们/g, '');
  const he = (cleaned.match(/他/g) || []).length;
  const she = (cleaned.match(/她/g) || []).length;
  if (he > she) return '他';
  if (she > he) return '她';
  return '';
}

interface ThreadTurn {
  role: 'user' | 'assistant';
  content: string;
}

interface Bubble {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  /** 只有 assistant 带选项 */
  options?: InterviewOption[];
  /** 该组选项里作者选了第几个 */
  picked?: number;
  /** 正在流式输出：气泡里显示光标，选项等 done 事件再挂 */
  streaming?: boolean;
}

export interface InterviewTags {
  title: string;
  description?: string;
  genre: string;
  era: string;
  plots: string[];
  moods: string[];
  length_type: string;
  perspective: string;
  audience: string;
}

interface Props {
  /** 第 2 步才开聊：第 1 步组件已经挂载（为了不丢对话），但不能白跑一次模型。 */
  active: boolean;
  tags: InterviewTags;
  /** 攒下来的设定（主角/动机/冲突/开场），落地时拼进 description */
  onSettledChange: (settled: Record<string, string>) => void;
  /** 攒够了，可以让作者点「开始写」 */
  onDoneChange: (done: boolean) => void;
}

export default function StoryInterviewPanel({ active, tags, onSettledChange, onDoneChange }: Props) {
  const [bubbles, setBubbles] = useState<Bubble[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [input, setInput] = useState('');
  const [stage, setStage] = useState('idea');
  const [done, setDone] = useState(false);
  const [missing, setMissing] = useState<string[]>([
    'protagonist', 'motivation', 'core_conflict', 'opening_hook',
  ]);

  // 这些走 ref：runTurn 是稳定回调，闭包里的 state 会过期。
  const threadRef = useRef<ThreadTurn[]>([]);
  const settledRef = useRef<Record<string, string>>({});
  const stageRef = useRef('idea');
  const tagsRef = useRef(tags);
  const loadingRef = useRef(false);
  const bubbleId = useRef(0);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const startedRef = useRef(false);
  const pronounRef = useRef<'他' | '她' | ''>('');

  tagsRef.current = tags;

  const scrollToBottom = useCallback(() => {
    // 等一帧，让新气泡先进入 DOM，否则滚到的是旧高度。
    requestAnimationFrame(() => {
      const el = bodyRef.current;
      if (el) el.scrollTop = el.scrollHeight;
    });
  }, []);

  const pushBubble = useCallback((b: Omit<Bubble, 'id'>): number => {
    bubbleId.current += 1;
    const id = bubbleId.current;
    setBubbles((list) => [...list, { ...b, id }]);
    return id;
  }, []);

  const runTurn = useCallback(
    async (raw: string) => {
      if (loadingRef.current) return;
      const text = raw.trim();
      const history = threadRef.current;
      const detectedPronoun = detectPronoun(text);
      if (detectedPronoun) pronounRef.current = detectedPronoun;

      // 先乐观上屏，失败再回滚（作者能立刻看到自己说了什么）
      const userBubbleId = text ? pushBubble({ role: 'user', text }) : null;

      loadingRef.current = true;
      setLoading(true);
      setError('');
      scrollToBottom();

      let assistantBubbleId: number | null = null;
      let result: InterviewTurnResult | null = null;
      try {
        for await (const ev of interviewTurnStream({
          tags: {
            title: tagsRef.current.title,
            description: tagsRef.current.description,
            genre: tagsRef.current.genre,
            era: tagsRef.current.era,
            plots: tagsRef.current.plots,
            moods: tagsRef.current.moods,
            length_type: tagsRef.current.length_type,
            perspective: tagsRef.current.perspective,
            audience: tagsRef.current.audience,
          },
          history,
          message: text,
          stage: stageRef.current,
          settled: settledRef.current,
        })) {
          if (ev.event === 'reply') {
            if (!ev.data) continue;
            if (assistantBubbleId === null) {
              assistantBubbleId = pushBubble({ role: 'assistant', text: ev.data, streaming: true });
            } else {
              const id = assistantBubbleId;
              setBubbles((list) => list.map((b) => (b.id === id ? { ...b, text: ev.data } : b)));
            }
            scrollToBottom();
          } else if (ev.event === 'done') {
            result = JSON.parse(ev.data) as InterviewTurnResult;
          } else if (ev.event === 'error') {
            throw new Error(parseSseError(ev.data, '这一轮没接上'));
          }
        }
        if (!result) throw new Error('这一轮没有收到完整回复');

        const nextSettled = {
          ...settledRef.current,
          ...result.bible_patch,
          ...(pronounRef.current ? { pronoun: pronounRef.current } : {}),
        };
        settledRef.current = nextSettled;
        stageRef.current = result.stage;
        setStage(result.stage);
        setMissing(result.missing);
        onSettledChange(nextSettled);
        setDone(result.done);
        onDoneChange(result.done);

        if (assistantBubbleId === null) {
          assistantBubbleId = pushBubble({ role: 'assistant', text: result.reply, options: result.options });
        } else {
          const id = assistantBubbleId;
          const final = result;
          setBubbles((list) =>
            list.map((b) =>
              b.id === id
                ? { ...b, text: final.reply, options: final.options, streaming: false }
                : b,
            ),
          );
        }

        threadRef.current = [
          ...history,
          ...(text ? [{ role: 'user' as const, content: text }] : []),
          { role: 'assistant', content: result.reply },
        ];
      } catch (err: unknown) {
        // 回滚到发送前：作者点重发时不会把同一句带上去两遍。
        setBubbles((list) => list.filter((b) => b.id !== assistantBubbleId && b.id !== userBubbleId));
        setInput(text);
        setError(err instanceof Error ? err.message : '这一轮没接上');
      } finally {
        loadingRef.current = false;
        setLoading(false);
        scrollToBottom();
        inputRef.current?.focus();
      }
    },
    [onDoneChange, onSettledChange, pushBubble, scrollToBottom],
  );

  // 进到第 2 步才自动问第一轮。StrictMode 双调用靠 ref 挡住，别让懒懒问两遍；
  // startedRef 也保证作者切回第 1 步再回来不会重开一轮。
  useEffect(() => {
    if (!active || startedRef.current) return;
    startedRef.current = true;
    void runTurn('');
  }, [active, runTurn]);

  const pick = (bubble: Bubble, index: number) => {
    if (loading || bubble.picked !== undefined) return;
    const option = bubble.options?.[index];
    if (!option) return;
    setBubbles((list) => list.map((b) => (b.id === bubble.id ? { ...b, picked: index } : b)));
    void runTurn(option.text);
  };

  const submitInput = () => {
    const text = input.trim();
    if (!text || loading) return;
    setInput('');
    void runTurn(text);
  };

  const latestOptions = bubbles.length
    ? bubbles[bubbles.length - 1].options
    : undefined;
  const stageIndex = Math.max(0, STAGE_ORDER.indexOf(stage as (typeof STAGE_ORDER)[number]));

  return (
    <div className="iv">
      <div className="iv-inner">
        <div className="iv-head">
          <div className="iv-head-row">
            <h4>懒懒的建书访谈</h4>
            <span className="iv-stage">{STAGE_LABEL[stage] || stage}</span>
          </div>
          <div className="iv-phases" aria-label="访谈阶段">
            {STAGE_ORDER.map((key, index) => (
              <span
                key={key}
                className="iv-phase"
                data-state={index < stageIndex ? 'done' : index === stageIndex ? 'current' : 'todo'}
                aria-current={index === stageIndex ? 'step' : undefined}
              >
                <i aria-hidden="true" />
                <em>{PHASE_LABEL[key]}</em>
              </span>
            ))}
          </div>
        </div>
        <div className="iv-progress" data-done={done}>
          {done && missing.length === 0
            ? '四件事都齐了，可以开始写书'
            : `还差 ${missing.length} 项：${missing.map((key) => FIELD_LABEL[key] || key).join('、')}${done ? '；也可以先开写' : ''}`}
        </div>

        <div className="iv-body" ref={bodyRef}>
          {bubbles.map((b) => (
            <div key={b.id} className="iv-msg" data-role={b.role}>
              {b.role === 'assistant' && (
                <span className="iv-avatar">
                  <img src="/assets/ip/popups/panda-avatar.png" alt="懒懒" />
                </span>
              )}
              <div className="iv-text" data-streaming={b.streaming || undefined}>
                {b.text}
                {b.streaming && <span className="iv-caret" aria-hidden="true" />}
              </div>
            </div>
          ))}

          {bubbles.length > 0 && bubbles[bubbles.length - 1].options && !loading && (
            <div className="iv-options">
              {bubbles[bubbles.length - 1].options!.map((o, i) => {
                const bubble = bubbles[bubbles.length - 1];
                return (
                  <button
                    key={i}
                    type="button"
                    className="iv-option"
                    data-picked={bubble.picked === i}
                    disabled={bubble.picked !== undefined}
                    onClick={() => pick(bubble, i)}
                  >
                    <span className="iv-key">{bubble.picked === i ? '✓' : i + 1}</span>
                    <span className="iv-option-main">
                      <span className="iv-option-text">{o.text}</span>
                      {o.hint && <span className="iv-option-hint">{o.hint}</span>}
                    </span>
                  </button>
                );
              })}
              <button
                type="button"
                className="iv-custom"
                onClick={() => inputRef.current?.focus()}
              >
                我自己说 →
              </button>
            </div>
          )}

          {loading && !bubbles.some((b) => b.streaming) && (
            <div className="iv-msg" data-role="assistant">
              <span className="iv-avatar">
                <img src="/assets/ip/popups/panda-avatar.png" alt="懒懒" />
              </span>
              <div className="iv-text iv-typing">
                <i /><i /><i />
              </div>
            </div>
          )}
        </div>

        {error && (
          <div className="iv-error">
            {error}
            <button
              type="button"
              onClick={() => {
                setError('');
                void runTurn(input);
              }}
            >
              重发
            </button>
          </div>
        )}

        {done && (
          <div className="iv-done">
            <b>{missing.length === 0 ? '四件事齐了，可以开始写书。' : '先按现在定下的开写。'}</b>
            <span>
              {missing.length === 0
                ? '主角、动机、核心冲突、开场都定了。点右下角「按访谈生成全书规划」直接排大纲，或「带设定直接建书」先手写第 1 章。'
                : `还差 ${missing.map((key) => FIELD_LABEL[key] || key).join('、')}，会在生成规划时自动补齐。想再补，也可以继续说。`}
            </span>
          </div>
        )}

        <div className="iv-foot">
          <textarea
            ref={inputRef}
            className="iv-input"
            rows={2}
            value={input}
            placeholder={latestOptions ? '也可以直接说你的想法…' : '接着说…'}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              // Enter 发送、Shift+Enter 换行：访谈是短句对话，不该逼人按按钮。
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submitInput();
              }
            }}
            disabled={loading}
          />
          <button
            type="button"
            className="iv-send"
            onClick={submitInput}
            disabled={loading || !input.trim()}
            aria-label="发送"
          >
            <ArrowUp size={16} />
          </button>
        </div>
      </div>
    </div>
  );
}
