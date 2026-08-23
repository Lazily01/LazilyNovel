/**
 * 首页 v2 · 一句话创作指令栏
 * 一级入口：placeholder 打字机轮播灵感句、聚焦辉光呼吸；
 * 回车提交 → 纸面圆形展开过场（veil）→ 打开创作向导。
 */
import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Feather, Sparkles } from 'lucide-react';

/** 打字机轮播的灵感句（Tab 可补全，循环展示） */
const TYPING_LINES = [
  '城市里最后一家书店要关门了，常客开始偷偷抄写禁书',
  '替人保管遗失记忆的快递员，收到一份写着自己名字的订单',
  '天文台确认那颗星正在离开，全镇为它办了一场告别演出',
  '她每天醒来都会忘记昨天，但日记里全是一个陌生人的笔迹',
  '高考前夜，全班突然收到一封写着自己未来的成绩单',
  'AI 法官第一次判决人类，被告席上站着的却是它的开发者',
  '老家拆迁前一天，我在祖宅墙缝里找到一封1987年的信',
  '世界陷入停电的第七天，城市里只剩下广播电台还在响',
  '她捡到一只会说话的猫，猫说能帮她找回失踪十年的哥哥',
  '孤儿院的孩子们每晚都会梦见同一座灯塔，灯塔在梦中呼唤他们',
];

const TYPE_SPEED_MS = 65;
const HOLD_MS = 2600;

interface Props {
  onLaunch: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

export default function CreateBar({ onLaunch }: Props) {
  const [text, setText] = useState('');
  const [typed, setTyped] = useState('');
  const [lineIdx, setLineIdx] = useState(0);
  const [veil, setVeil] = useState(false);
  const [closing, setClosing] = useState(false);
  const timeouts = useRef<number[]>([]);
  const typing = useRef<number | null>(null);

  // Tab 补全：把当前轮播灵感句打字机式填入输入框（仅未输入时）
  const typeInto = (s: string) => {
    if (typing.current !== null) window.clearInterval(typing.current);
    setText('');
    let i = 0;
    typing.current = window.setInterval(() => {
      i += 2;
      setText(s.slice(0, i));
      if (i >= s.length && typing.current !== null) {
        window.clearInterval(typing.current);
        typing.current = null;
      }
    }, 22);
  };

  // placeholder 打字机轮播：逐字打出一句灵感，打完停留，换下一句
  useEffect(() => {
    let charIdx = 0;
    let timer: number;
    const full = TYPING_LINES[lineIdx];
    const tick = () => {
      charIdx++;
      if (charIdx <= full.length) {
        setTyped(full.slice(0, charIdx) + '▍');
        timer = window.setTimeout(tick, TYPE_SPEED_MS);
      } else {
        // 打完：去掉光标光斑，停留后换下一句
        setTyped(full);
        timer = window.setTimeout(() => {
          setLineIdx((i) => (i + 1) % TYPING_LINES.length);
        }, HOLD_MS);
      }
    };
    setTyped('');
    timer = window.setTimeout(tick, 500);
    return () => window.clearTimeout(timer);
  }, [lineIdx]);

  // 卸载清理
  useEffect(
    () => () => {
      timeouts.current.forEach((id) => window.clearTimeout(id));
    },
    [],
  );

  const submit = () => {
    const prompt = text.trim();
    if (!prompt || veil) return;
    setVeil(true);
    timeouts.current.push(
      window.setTimeout(() => {
        onLaunch({ prompt, genre: '都市', audience: '全频', length: '长篇' });
        // 幕布淡出，让向导弹窗浮在首页之上
        setClosing(true);
        timeouts.current.push(
          window.setTimeout(() => {
            setVeil(false);
            setClosing(false);
          }, 480),
        );
      }, 1400),
    );
  };

  return (
    <section className="hv2-cmd-zone" aria-label="一句话创作">
      <div className="hv2-cmd-hint">
        <Sparkles size={13} />
        一句话创作——描述你的故事，向导会补齐设定与大纲
      </div>
      <div className="hv2-cmd">
        <span className="hv2-cmd-spark">
          <Feather size={18} />
        </span>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              submit();
            } else if (e.key === 'Tab' && !text.trim()) {
              e.preventDefault();
              typeInto(TYPING_LINES[lineIdx]);
            }
          }}
          placeholder={typed}
          aria-label="一句话故事描述"
          title="Tab 补全灵感"
        />
        <span className="hv2-cmd-chip">
          <b>↵</b>开始创作
        </span>
        <button className="hv2-cmd-send" onClick={submit} aria-label="提交创作">
          <ArrowRight size={18} />
        </button>
      </div>

      {veil && (
        <div className={`hv2-veil${closing ? ' out' : ''}`} role="status" aria-live="polite">
          <div className="hv2-veil-disc" />
          <div>
            <div className="hv2-veil-body">
              <div className="hv2-eyebrow">铺纸研墨</div>
              <h2>正在铺开稿纸</h2>
              <span className="hv2-veil-pen">
                <Feather size={22} />
              </span>
            </div>
            <p className="hv2-veil-quote">故事的第一行，其实你已经写好了。</p>
          </div>
        </div>
      )}
    </section>
  );
}
