/**
 * 首页 v2 · 一句话创作指令栏
 * 一级入口：提示语轮换、示例打字机填入、聚焦辉光呼吸；
 * 回车提交 → 纸面圆形展开过场（veil）→ 打开创作向导。
 */
import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Feather, Sparkles } from 'lucide-react';

const PLACEHOLDERS = [
  '用一句话写一个故事，例如：城市里最后一家书店要关门了…',
  '把脑子里的画面写下来，我替你把它展开成世界…',
  '从一句灵感出发，设定、角色、大纲我来补齐…',
];

const SUGGESTIONS = [
  '城市里最后一家书店要关门了，常客开始偷偷抄写禁书',
  '替人保管遗失记忆的快递员，收到一份写着自己名字的订单',
  '天文台确认那颗星正在离开，全镇为它办了一场告别演出',
];

interface Props {
  onLaunch: (params: { prompt: string; genre: string; audience: string; length: string }) => void;
}

export default function CreateBar({ onLaunch }: Props) {
  const [text, setText] = useState('');
  const [phIdx, setPhIdx] = useState(0);
  const [veil, setVeil] = useState(false);
  const [closing, setClosing] = useState(false);
  const timeouts = useRef<number[]>([]);
  const typing = useRef<number | null>(null);

  // 提示语轮换
  useEffect(() => {
    const id = window.setInterval(() => setPhIdx((i) => (i + 1) % PLACEHOLDERS.length), 3600);
    return () => window.clearInterval(id);
  }, []);

  // 卸载清理
  useEffect(
    () => () => {
      timeouts.current.forEach((id) => window.clearTimeout(id));
      if (typing.current !== null) window.clearInterval(typing.current);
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

  // 点击示例：打字机填入输入框
  const pick = (s: string) => {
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
          onKeyDown={(e) => e.key === 'Enter' && submit()}
          placeholder={PLACEHOLDERS[phIdx]}
          aria-label="一句话故事描述"
        />
        <span className="hv2-cmd-chip">
          <b>↵</b>开始创作
        </span>
        <button className="hv2-cmd-send" onClick={submit} aria-label="提交创作">
          <ArrowRight size={18} />
        </button>
      </div>
      <div className="hv2-sugs">
        {SUGGESTIONS.map((s) => (
          <button key={s} className="hv2-sug" onClick={() => pick(s)}>
            {s.length > 22 ? `${s.slice(0, 22)}…` : s}
          </button>
        ))}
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
