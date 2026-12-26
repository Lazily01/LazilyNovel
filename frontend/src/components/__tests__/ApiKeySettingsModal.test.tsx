import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ApiKeySettingsModal from '../ApiKeySettingsModal';
import { listLLMServices, saveLLMService, getLLMServiceApiKey } from '../../lib/api/llmServices';
import { setThinkingMode, testLLMEndpointInline } from '../../lib/api';
import { listTaskModels, setTaskModel } from '../../lib/api/taskModels';

vi.mock('../../lib/api/llmServices', () => ({
  listLLMServices: vi.fn(),
  saveLLMService: vi.fn(),
  deleteLLMService: vi.fn(),
  getLLMServiceApiKey: vi.fn(),
}));
vi.mock('../../lib/api/taskModels', () => ({
  listTaskModels: vi.fn(),
  setTaskModel: vi.fn(),
}));
vi.mock('../../lib/api', () => ({
  fetchMe: vi.fn().mockResolvedValue({}),
  getThinkingMode: vi.fn().mockResolvedValue({ budget: 0 }),
  setThinkingMode: vi.fn().mockResolvedValue({ budget: 4096 }),
  listModels: vi.fn(),
  testLLMEndpointInline: vi.fn(),
  runDiagnostics: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const model = {
  id: 18,
  name: 'DeepSeek',
  model: 'deepseek-v4-flash',
  kind: 'text' as const,
  base_url: 'https://example.com/v1',
  is_active: true,
  sort_order: 0,
  api_key_masked: '***fake',
  created_at: '',
  updated_at: '',
  extraction_mode: 'auto',
  protocol: 'openai' as const,
  max_output_tokens: null,
  capabilities: null,
};
const service = {
  id: 2,
  name: '火山',
  kind: 'text' as const,
  base_url: 'https://example.com/v1',
  revision: 1,
  has_api_key: true,
  models: [model],
};

describe('service-owned models', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    Element.prototype.hasPointerCapture ??= () => false;
    Element.prototype.setPointerCapture ??= () => {};
    Element.prototype.releasePointerCapture ??= () => {};
    Element.prototype.scrollIntoView ??= () => {};
    vi.mocked(listLLMServices).mockResolvedValue([service]);
    vi.mocked(getLLMServiceApiKey).mockResolvedValue({ api_key: 'sk-plain-secret-key-12345' });
    vi.mocked(listTaskModels).mockResolvedValue([
      { task: 'agent', label: 'AI 对话', endpoint_id: 18 },
    ]);
    vi.mocked(setTaskModel).mockResolvedValue({ task: 'agent', label: 'AI 对话', endpoint_id: 19 });
  });

  it('adds a model inside one service and saves stable child IDs', async () => {
    vi.mocked(saveLLMService).mockResolvedValue(service);
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');
    fireEvent.click(screen.getByRole('button', { name: '添加模型' }));
    expect(screen.getAllByRole('button', { name: /火山.*个模型/ })).toHaveLength(1);
    fireEvent.change(screen.getAllByLabelText('模型显示名称')[1], { target: { value: 'Kimi' } });
    fireEvent.change(screen.getAllByLabelText('模型 ID')[1], { target: { value: 'kimi' } });
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }));
    await waitFor(() =>
      expect(saveLLMService).toHaveBeenCalledWith(
        2,
        expect.objectContaining({
          revision: 1,
          api_key: undefined,
          models: [
            { id: 18, name: 'DeepSeek', model: 'deepseek-v4-flash' },
            { name: 'Kimi', model: 'kimi' },
          ],
        }),
      ),
    );
  });

  it('tests a child using the shared service credential reference', async () => {
    vi.mocked(testLLMEndpointInline).mockResolvedValue({ ok: true, message: '连接成功' });
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');
    fireEvent.click(screen.getByRole('button', { name: '测试' }));
    await screen.findByText('成功：连接成功');
    expect(testLLMEndpointInline).toHaveBeenCalledWith(
      expect.objectContaining({ service_id: 2, model: 'deepseek-v4-flash', api_key: undefined }),
    );
  });

  it('collapses the service list without losing the editor', async () => {
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');
    fireEvent.click(screen.getByRole('button', { name: '收起服务侧栏' }));
    expect(screen.getByRole('button', { name: '展开服务侧栏' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByDisplayValue('deepseek-v4-flash')).toBeInTheDocument();
  });

  it('toggles API key visibility to show decrypted key in plaintext', async () => {
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    const eyeBtn = screen.getByRole('button', { name: '显示密钥' });
    const keyInput = screen.getByPlaceholderText('已保存 · 留空保持不变') as HTMLInputElement;

    // Initially password masked with dots
    expect(keyInput.type).toBe('password');
    expect(keyInput.value).toBe('•'.repeat(88));

    // Click eye button to reveal
    fireEvent.click(eyeBtn);
    await waitFor(() => expect(getLLMServiceApiKey).toHaveBeenCalledWith(2));

    // Input switches to plaintext and shows decrypted secret
    expect(keyInput.type).toBe('text');
    expect(keyInput.value).toBe('sk-plain-secret-key-12345');

    // Click again to hide
    const hideBtn = screen.getByRole('button', { name: '隐藏密钥' });
    fireEvent.click(hideBtn);
    expect(keyInput.type).toBe('password');
    expect(keyInput.value).toBe('•'.repeat(88));
  });

  it('displays custom styled confirmation dialog when discarding unsaved changes', async () => {
    const onClose = vi.fn();
    render(<ApiKeySettingsModal open onClose={onClose} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    // Make a change
    fireEvent.change(screen.getByPlaceholderText('例如：火山方舟'), { target: { value: '火山更新版' } });

    // Click close
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    expect(onClose).not.toHaveBeenCalled();

    // Custom confirm dialog appears
    expect(screen.getByRole('heading', { name: '有未保存的修改' })).toBeInTheDocument();
    expect(screen.getByText('当前服务配置有未保存的修改，确定要放弃修改吗？')).toBeInTheDocument();

    // Click "继续编辑"
    fireEvent.click(screen.getByRole('button', { name: '继续编辑' }));
    expect(screen.queryByRole('heading', { name: '有未保存的修改' })).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();

    // Click close again and choose "确定放弃"
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    fireEvent.click(screen.getByRole('button', { name: '确定放弃' }));
    expect(onClose).toHaveBeenCalled();
  });

  it('displays custom styled confirmation dialog when removing an existing model', async () => {
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    // Click remove model
    fireEvent.click(screen.getByRole('button', { name: '移除模型 DeepSeek' }));

    // Custom confirm dialog appears
    expect(screen.getByText('移除模型')).toBeInTheDocument();
    expect(screen.getByText(/确定要从该服务移除模型「DeepSeek」吗/)).toBeInTheDocument();

    // Confirm removal
    fireEvent.click(screen.getByRole('button', { name: '确认移除' }));
    expect(screen.queryByDisplayValue('deepseek-v4-flash')).not.toBeInTheDocument();
  });

  it('places thinking preference inside 任务与偏好 and saves selected tier immediately', async () => {
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    // Thinking preference should no longer be inside the left provider sidebar
    expect(screen.queryByRole('radiogroup', { name: '思考偏好' })).not.toBeInTheDocument();
    expect(screen.queryByText('思考偏好')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '任务与偏好' }));

    const group = await screen.findByRole('radiogroup', { name: '思考偏好' });
    expect(group).toBeInTheDocument();
    const offRadio = screen.getByRole('radio', { name: /关闭/ });
    expect(offRadio).toHaveAttribute('aria-checked', 'true');

    const deepRadio = screen.getByRole('radio', { name: /深度思考/ });
    fireEvent.click(deepRadio);

    await waitFor(() => expect(setThinkingMode).toHaveBeenCalledWith(4096));
    expect(deepRadio).toHaveAttribute('aria-checked', 'true');
  });

  it('routes task models via custom warm dropdown and saves task assignments', async () => {
    const secondModel = { ...model, id: 19, name: '高级模型', model: 'glm-5.3-flash' };
    vi.mocked(listLLMServices).mockResolvedValue([{ ...service, models: [model, secondModel] }]);

    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    fireEvent.click(screen.getByRole('button', { name: '任务与偏好' }));

    const trigger = await screen.findByRole('combobox', { name: 'AI 对话' });
    expect(trigger).toHaveTextContent('火山 / DeepSeek · deepseek-v4-flash');

    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
    fireEvent.click(trigger);

    const nextOption = await screen.findByRole('option', { name: '火山 / 高级模型 · glm-5.3-flash' });
    fireEvent.click(nextOption);

    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'AI 对话' })).toHaveTextContent('火山 / 高级模型 · glm-5.3-flash'),
    );

    fireEvent.click(screen.getByRole('button', { name: '保存任务分配' }));
    await waitFor(() => expect(setTaskModel).toHaveBeenCalledWith('agent', 19, null));
  });

  it('closes an open dropdown on first Escape without closing the modal', async () => {
    const onClose = vi.fn();
    render(<ApiKeySettingsModal open onClose={onClose} />);
    await screen.findByDisplayValue('deepseek-v4-flash');

    fireEvent.click(screen.getByRole('button', { name: '任务与偏好' }));
    const trigger = await screen.findByRole('combobox', { name: 'AI 对话' });
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
    fireEvent.click(trigger);

    const listbox = await screen.findByRole('listbox');
    expect(listbox).toBeInTheDocument();

    fireEvent.keyDown(listbox, { key: 'Escape', code: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument());
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(document, { key: 'Escape', code: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

