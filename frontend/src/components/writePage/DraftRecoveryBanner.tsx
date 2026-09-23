/**
 * 未保存草稿恢复提示。
 *
 * 浮在页面顶部的中性提示，不做自动应用：恢复会覆盖编辑器里的当前内容，
 * 必须由作者确认（内容可能来自上次会话，也可能与另一处的修改冲突）。
 */
import { AlertTriangle } from 'lucide-react';
import type { Draft } from './draftStore';

interface Props {
  draft: Draft | null;
  onRestore: () => void;
  onDiscard: () => void;
}

function formatAt(at: number): string {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return '刚才';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export default function DraftRecoveryBanner({ draft, onRestore, onDiscard }: Props) {
  if (!draft) return null;
  return (
    <div className="dr-banner" role="alert">
      <span className="dr-ic">
        <AlertTriangle size={13} />
      </span>
      <span className="dr-text">发现未保存的内容（{formatAt(draft.at)}）</span>
      <button type="button" className="dr-btn primary" onClick={onRestore}>
        恢复
      </button>
      <button type="button" className="dr-btn" onClick={onDiscard}>
        丢弃
      </button>
    </div>
  );
}
