/**
 * 漫画页"角色外貌卡"折叠面板。
 *
 * 数据来源 3 层：
 * - story（首页设置的全局角色卡）
 * - asset_group（资产组级）
 * - chapter（本话覆盖）
 * 父组件负责 fetch + persist；本组件只渲染并向上抛事件。
 */
import { ChevronDown, ChevronUp, Pencil, RefreshCw } from 'lucide-react';
import type { CharacterSource } from '../api';

interface Props {
  text: string;
  source: CharacterSource;
  expanded: boolean;
  editing: boolean;
  draft: string;
  saving: boolean;
  onToggleExpanded: () => void;
  onStartEdit: () => void;
  onCancelEdit: () => void;
  onDraftChange: (next: string) => void;
  onSave: () => Promise<void>;
  onResetToGlobal: () => Promise<void>;
}

export default function CharacterProfileCard({
  text,
  source,
  expanded,
  editing,
  draft,
  saving,
  onToggleExpanded,
  onStartEdit,
  onCancelEdit,
  onDraftChange,
  onSave,
  onResetToGlobal,
}: Props) {
  return (
    <div className="mb-4 rounded-[1.6rem] manuscript-card overflow-hidden">
      <button
        onClick={onToggleExpanded}
        className="w-full flex items-center justify-between px-4 py-2.5 text-xs font-semibold text-[#6f513b] hover:bg-[#fff8ea]/70 transition"
      >
        <span className="flex items-center gap-1.5">
          <span className="text-base">🎭</span>
          角色外貌卡
          {text && source === 'story' && (
            <span className="text-[10px] font-normal px-2 py-0.5 rounded-full bg-blue-100 text-blue-600">继承首页</span>
          )}
          {text && source === 'asset_group' && (
            <span className="text-[10px] font-normal px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-600">设定组</span>
          )}
          {text && source === 'chapter' && (
            <span className="text-[10px] font-normal px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-600">本话自定义</span>
          )}
          {!text && <span className="text-slate-400">（未设定）</span>}
        </span>
        {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>

      {expanded && (
        <div className="px-4 pb-3">
          {editing ? (
            <>
              <textarea
                value={draft}
                onChange={(e) => onDraftChange(e.target.value)}
                className="w-full bg-[#fffdf7]/80 text-xs text-[#4f3a2a] rounded-2xl p-3 resize-none outline-none border border-amber-900/10 focus:border-amber-700/30 focus:ring-2 focus:ring-amber-700/15 leading-relaxed transition"
                rows={12}
                placeholder={`角色名：塞蕾娜\n性别：女\n发色与发型：银灰色长发...\n（粘贴完整角色卡）`}
                autoFocus
              />
              <div className="flex justify-end gap-2 mt-2">
                <button
                  onClick={onCancelEdit}
                  className="px-3 py-1.5 text-xs rounded-full text-slate-500 hover:text-slate-700 hover:bg-white/60 transition"
                >
                  取消
                </button>
                <button
                  disabled={saving}
                  onClick={() => onSave()}
                  className="px-4 py-1.5 text-xs rounded-full bookmark-button disabled:opacity-40 transition hover:scale-105"
                >
                  {saving ? '保存中…' : '保存（本话覆盖）'}
                </button>
              </div>
            </>
          ) : text ? (
            <>
              <pre className="text-xs text-[#6f513b] leading-relaxed whitespace-pre-wrap max-h-48 overflow-y-auto bg-[#fffdf7]/60 rounded-2xl p-3">
                {text}
              </pre>
              <div className="mt-2 flex items-center gap-3 flex-wrap">
                <button
                  onClick={onStartEdit}
                  className="flex items-center gap-1 text-xs text-[#8b5e3c] hover:text-[#5f3d28] transition"
                >
                  <Pencil size={11} /> 编辑
                </button>
                {source === 'chapter' && (
                  <button
                    onClick={() => onResetToGlobal()}
                    className="flex items-center gap-1 text-xs text-blue-500 hover:text-blue-700 transition"
                  >
                    <RefreshCw size={11} /> 恢复全局设定
                  </button>
                )}
              </div>
            </>
          ) : (
            <button
              onClick={onStartEdit}
              className="text-xs text-emerald-500 hover:text-emerald-700 transition"
            >
              + 添加角色卡（粘贴 AI 生成的角色外貌描述）
            </button>
          )}
        </div>
      )}
    </div>
  );
}
