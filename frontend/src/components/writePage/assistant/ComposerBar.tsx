/**
 * 输入栏：输入框内部携带工具行（选择提示词/模型/发送）。
 * 从 AssistantChatPanel 拆出：模型选择器（agent 槽位）完全自包含。
 */
import { forwardRef, useEffect, useState, useRef } from 'react';
import { ArrowUp, Check, ChevronDown, Square } from 'lucide-react';
import { toast } from 'sonner';
import { listLLMEndpoints, type LLMEndpoint } from '../../../lib/api';


interface ComposerBarProps {
  modelEndpointId?: number | null;
  onModelEndpointChange?: (id: number | null) => void;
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
  /** 300 字试笔：用不同声线各写一段开头，先选声线再写全章 */
  onProbe?: () => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
}

const ComposerBar = forwardRef<HTMLTextAreaElement, ComposerBarProps>(function ComposerBar(
  {
    modelEndpointId,
    onModelEndpointChange,
    input,
    onInputChange,
    onSend,
    onStop,
    sending,
    hasQuote,
    styleTemplateName,
    onOpenStyle,
    onProbe,
    onKeyDown,
  },
  inputRef,
) {
  // 对话底部：模型切换器（agent 槽位）
  const [textEndpoints, setTextEndpoints] = useState<LLMEndpoint[]>([]);
  const [defaultEndpointId, setDefaultEndpointId] = useState<number | null>(null);
  const agentEndpointId = modelEndpointId ?? null;
  const effectiveId = agentEndpointId ?? defaultEndpointId;
  const selectedModel = textEndpoints.find(e => e.id === effectiveId);
  const agentModelName = selectedModel?.service_name || selectedModel?.name || (effectiveId != null ? '所选模型不可用' : '未配置');
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const pickerRef = useRef<HTMLDivElement>(null);
  const modelButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!modelMenuOpen) return;
    pickerRef.current?.querySelector<HTMLButtonElement>('button[aria-checked="true"]')?.focus();
    const onPointerDown = (e: PointerEvent) => {
      if (!pickerRef.current?.contains(e.target as Node)) setModelMenuOpen(false);
    };
    const onEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setModelMenuOpen(false);
        modelButtonRef.current?.focus();
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onEscape);
    };
  }, [modelMenuOpen]);

  const selectionRef = useRef(modelEndpointId);
  selectionRef.current = modelEndpointId;
  const changeRef = useRef(onModelEndpointChange);
  changeRef.current = onModelEndpointChange;

  // 加载端点与 agent 槽位路由（显示当前对话模型名）
  useEffect(() => {
    let cancelled = false;
    const refresh = async () => {
      try {
        const eps = await listLLMEndpoints();
        if (cancelled) return;
        const text = eps.filter((e) => e.kind === 'text');
        setTextEndpoints(text);
        const firstId = text[0]?.id ?? null;
        setDefaultEndpointId(firstId);
        if (selectionRef.current == null && firstId != null) changeRef.current?.(firstId);
      } catch {
        if (!cancelled) toast.error('模型列表加载失败，请重新打开对话面板');
      }
    };
    void refresh();
    window.addEventListener('llm-endpoints-updated', refresh);
    return () => {
      window.removeEventListener('llm-endpoints-updated', refresh);
      cancelled = true;
    };
  }, []);

  const handleSwitchModel = (id: number | null) => {
    onModelEndpointChange?.(id);
    setModelMenuOpen(false);
    modelButtonRef.current?.focus();
  };

  return (
    <div className="wp2-composer-wrap">
      <div className="wp2-chat-input">
        <textarea
          id="assistant-chat-input"
          aria-label="给懒懒的消息"
          ref={inputRef}
          value={input}
          onChange={(e) => onInputChange(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={hasQuote ? '关于这段文字，你想问什么？' : '讨论剧情，或选中正文引用提问…'}
          rows={2}
          className="wp2-composer-textarea"
          disabled={sending}
        />
        {/* 工具行（输入框内部） */}
        <div className="wp2-chat-model-row">
          {onProbe && (
            <button
              type="button"
              onClick={onProbe}
              title="300 字试笔：用不同声线各写一段开头，先选声线再写全章"
              className="wp2-chat-model-btn wp2-prompt-button"
            >
              <span className="wp2-prompt-label">300字试笔</span>
            </button>
          )}
          <button
            onClick={onOpenStyle}
            title="叠加模板（可选）：叠加在写章文风上"
            aria-label={styleTemplateName ? `叠加模板：${styleTemplateName}` : '选择文风模板'}
            className="wp2-chat-model-btn wp2-prompt-button"
          >
            <span className="wp2-prompt-label">{styleTemplateName ? `叠加模板：${styleTemplateName}` : '叠加模板'}</span>
            <span className="wp2-prompt-chevron"><ChevronDown size={12} /></span>
          </button>
          <div className="wp2-model-picker" ref={pickerRef}>
            <button
              ref={modelButtonRef}
              className="wp2-chat-model-btn model"
              data-state={sending ? 'busy' : undefined}
              onClick={() => setModelMenuOpen((v) => !v)}
              aria-label={`对话模型：${agentModelName}${selectedModel ? ` · ${selectedModel.model}` : ''}`}
              aria-expanded={modelMenuOpen}
              aria-haspopup="menu"
              disabled={sending}
              title="切换当前对话模型"
            >
              <span className="wp2-model-trigger-text" title={selectedModel ? `${agentModelName} · ${selectedModel.model}` : agentModelName}>
                {selectedModel ? '对话模型' : agentModelName}
              </span>
              <ChevronDown size={10} className={`transition-transform ${modelMenuOpen ? 'rotate-180' : ''}`} />
            </button>
            {modelMenuOpen && (
              <div className="wp2-model-menu" role="menu" aria-label="已配置的对话模型" onKeyDown={(e) => {
                if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
                e.preventDefault();
                const options = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button'));
                const index = options.indexOf(document.activeElement as HTMLButtonElement);
                const next = e.key === 'Home' ? 0 : e.key === 'End' ? options.length - 1
                  : (index + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
                options[next]?.focus();
              }}>
                <div className="wp2-model-menu-t">对话模型</div>
                {textEndpoints.length === 0 && <div className="wp2-model-menu-t">还没有可用的对话模型</div>}
                {textEndpoints.map((ep) => (
                  <button
                    key={ep.id}
                    role="menuitemradio"
                    aria-checked={effectiveId === ep.id}
                    className={effectiveId === ep.id ? 'on' : ''}
                    onClick={() => void handleSwitchModel(ep.id)}
                  >
                    <span className="wp2-model-option-text">
                      <span className="wp2-model-menu-name">{ep.service_name && ep.service_name !== ep.name ? `${ep.service_name} / ${ep.name}` : ep.name}</span>
                      <span className="wp2-model-menu-model">{ep.model}</span>
                    </span>
                    {effectiveId === ep.id && <Check size={15} aria-hidden="true" />}
                  </button>
                ))}
                <div className="wp2-model-menu-note">只切换当前对话的模型</div>
              </div>
            )}
          </div>
          <button
            onClick={() => (sending ? onStop() : onSend())}
            disabled={!sending && !input.trim()}
            className={`wp2-chat-send ${sending ? 'stop' : ''}`}
            title={sending ? '停止生成' : '发送（Enter）'}
            aria-label={sending ? '停止回复' : '发送给懒懒'}
          >
            {sending ? <Square size={13} /> : <ArrowUp size={15} />}
          </button>
        </div>
      </div>
    </div>
  );
});

export default ComposerBar;
