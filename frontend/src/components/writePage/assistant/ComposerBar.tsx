/**
 * 输入栏：输入框内部携带工具行（选择提示词/模型/发送）。
 * 从 AssistantChatPanel 拆出：模型选择器（agent 槽位）完全自包含。
 */
import { forwardRef, useEffect, useState } from 'react';
import { ArrowUp, ChevronDown, Square } from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../../lib/errors';
import { listLLMEndpoints, type LLMEndpoint } from '../../../lib/api';
import { listTaskModels, setTaskModel } from '../../../lib/api/taskModels';

interface ComposerBarProps {
  input: string;
  onInputChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  sending: boolean;
  /** 引用模式下输入框占位文案区分 */
  hasQuote: boolean;
  /** 风格模板名（选中后按钮展示） */
  styleTemplateName: string | null;
  onOpenStyle: () => void;
  onOpenWorkflow: () => void;
  onOpenToolbox: () => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
}

const ComposerBar = forwardRef<HTMLTextAreaElement, ComposerBarProps>(function ComposerBar(
  { input, onInputChange, onSend, onStop, sending, hasQuote, styleTemplateName, onOpenStyle, onOpenWorkflow, onOpenToolbox, onKeyDown },
  inputRef,
) {
  // 对话底部：模型切换器（agent 槽位）
  const [textEndpoints, setTextEndpoints] = useState<LLMEndpoint[]>([]);
  const [agentEndpointId, setAgentEndpointId] = useState<number | null>(null);
  const [agentModelName, setAgentModelName] = useState('');
  const [modelMenuOpen, setModelMenuOpen] = useState(false);

  // 加载端点与 agent 槽位路由（显示当前对话模型名）
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [tms, eps] = await Promise.all([listTaskModels(), listLLMEndpoints()]);
        if (cancelled) return;
        const text = eps.filter((e) => e.kind === 'text');
        setTextEndpoints(text);
        const agentId = tms.find((t) => t.task === 'agent')?.endpoint_id ?? null;
        setAgentEndpointId(agentId);
        const name =
          agentId != null
            ? text.find((e) => e.id === agentId)?.name
            : text.find((e) => e.is_active)?.name;
        setAgentModelName(name || '未配置');
      } catch {
        /* 静默 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSwitchModel = async (id: number | null) => {
    const prevId = agentEndpointId;
    const prevName = agentModelName;
    const name =
      id != null
        ? textEndpoints.find((e) => e.id === id)?.name
        : textEndpoints.find((e) => e.is_active)?.name;
    setAgentEndpointId(id);
    setAgentModelName(name || '未配置');
    setModelMenuOpen(false);
    try {
      await setTaskModel('agent', id);
    } catch (err) {
      setAgentEndpointId(prevId);
      setAgentModelName(prevName);
      toast.error(errorMessage(err, '切换模型失败'));
    }
  };

  return (
    <div className="shrink-0 border-t border-[var(--c-border)] px-3 pb-3 pt-2.5">
      <div className="wp2-chat-input">
        <textarea
          id="assistant-chat-input"
          ref={inputRef}
          value={input}
          onChange={(e) => onInputChange(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={hasQuote ? '对话模式：关于这段文字，你想问什么？' : '对话模式：输入问题或指令，选中正文可引用提问…'}
          rows={1}
          className="min-h-[30px] max-h-32 flex-1 resize-none overflow-auto bg-transparent py-1 text-[12px] leading-6 text-[var(--c-text)] outline-none placeholder:text-[var(--c-text-mute)] disabled:opacity-50"
          disabled={sending}
        />
        {/* 工具行（输入框内部） */}
        <div className="wp2-chat-model-row">
          <button
            onClick={onOpenStyle}
            title="选择提示词/风格模板：注入写作引擎的文风"
            className="wp2-chat-model-btn"
          >
            {styleTemplateName || '选择提示词'}
            <ChevronDown size={11} />
          </button>
          <button
            onClick={onOpenWorkflow}
            title="流程模板：一键成书 / 番茄爆款启动 / 补齐细纲 / 去 AI 味精修 等"
            className="wp2-chat-model-btn"
          >
            流程模板
          </button>
          <button
            onClick={onOpenToolbox}
            title="要素生成器：书名/人名/地名/道具/势力/场景/梗概/力量体系"
            className="wp2-chat-model-btn"
          >
            素材
          </button>
          <div className="wp2-model-picker">
            <button
              className="wp2-chat-model-btn model"
              onClick={() => setModelMenuOpen((v) => !v)}
              aria-expanded={modelMenuOpen}
              aria-haspopup="menu"
              title="切换对话模型（AI 对话槽位）"
            >
              <span className="wp2-model-dot" />
              {agentModelName || '模型'}
              <ChevronDown size={10} className={`transition-transform ${modelMenuOpen ? 'rotate-180' : ''}`} />
            </button>
            {modelMenuOpen && (
              <div className="wp2-model-menu" role="menu">
                <div className="wp2-model-menu-t">对话模型 · 只影响编排，写作走任务路由</div>
                <button
                  role="menuitem"
                  className={agentEndpointId == null ? 'on' : ''}
                  onClick={() => void handleSwitchModel(null)}
                >
                  <span className="wp2-model-menu-name">跟随默认</span>
                  <span className="wp2-model-menu-model">
                    {textEndpoints.find((e) => e.is_active)?.name ?? ''}
                  </span>
                </button>
                {textEndpoints.map((ep) => (
                  <button
                    key={ep.id}
                    role="menuitem"
                    className={agentEndpointId === ep.id ? 'on' : ''}
                    onClick={() => void handleSwitchModel(ep.id)}
                  >
                    <span className="wp2-model-menu-name">{ep.name}</span>
                    <span className="wp2-model-menu-model">{ep.model}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <span className="flex-1" />
          <button
            onClick={() => (sending ? onStop() : onSend())}
            disabled={!sending && !input.trim()}
            className={`wp2-chat-send ${sending ? 'stop' : ''}`}
            title={sending ? '停止生成' : '发送（Enter）'}
          >
            {sending ? <Square size={13} /> : <ArrowUp size={15} />}
          </button>
        </div>
      </div>
    </div>
  );
});

export default ComposerBar;
