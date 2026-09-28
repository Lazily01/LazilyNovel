import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import ApiKeySettingsModal from '../ApiKeySettingsModal';
import {
  createLLMEndpoint, fetchMe, getThinkingMode, listLLMEndpoints, testLLMEndpoint,
} from '../../lib/api';
import type { LLMEndpoint } from '../../lib/api';

vi.mock('../../lib/api', () => ({
  createLLMEndpoint: vi.fn(),
  fetchMe: vi.fn(),
  getThinkingMode: vi.fn(),
  listLLMEndpoints: vi.fn(),
  testLLMEndpoint: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), info: vi.fn(), success: vi.fn() } }));

const savedEndpoint: LLMEndpoint = {
  id: 7,
  kind: 'text',
  name: '已保存模型',
  base_url: 'https://saved.example.com/v1',
  model: 'saved-model',
  is_active: true,
  sort_order: 0,
  api_key_masked: '****test',
  created_at: '2026-09-27T00:00:00Z',
  updated_at: '2026-09-27T00:00:00Z',
  extraction_mode: 'auto',
  protocol: 'openai',
  max_output_tokens: null,
  capabilities: null,
};

describe('ApiKeySettingsModal endpoint form', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getThinkingMode).mockResolvedValue({ budget: 0 });
    vi.mocked(listLLMEndpoints).mockResolvedValue([]);
  });

  it('keeps Anthropic template fields and protocol after selecting it', async () => {
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByRole('button', { name: 'Anthropic Claude' });

    fireEvent.click(screen.getByRole('button', { name: 'Anthropic Claude' }));

    expect(screen.getByLabelText('名称（自定义）*')).toHaveValue('Anthropic Claude');
    expect(screen.getByLabelText('Base URL*')).toHaveValue('https://api.anthropic.com');
    expect(screen.getByLabelText('Model（模型名 / Endpoint ID）*')).toHaveValue('claude-sonnet-4-20250514');
    expect(screen.getByLabelText('接口协议（决定 URL 路径与可用参数，先定它）')).toHaveValue('anthropic');
    await waitFor(() => {
      expect(screen.getByLabelText('名称（自定义）*')).toHaveValue('Anthropic Claude');
    });
  });

  it('keeps the template after switching from an existing endpoint to new', async () => {
    vi.mocked(listLLMEndpoints).mockResolvedValue([savedEndpoint]);
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByText('编辑 · 已保存模型');
    fireEvent.click(screen.getAllByTitle('新建')[0]);
    fireEvent.click(await screen.findByRole('button', { name: 'Anthropic Claude' }));

    expect(screen.getByLabelText('Base URL*')).toHaveValue('https://api.anthropic.com');
    expect(screen.getByLabelText('接口协议（决定 URL 路径与可用参数，先定它）')).toHaveValue('anthropic');
  });

  it('tests saved endpoint settings, not unsaved field edits', async () => {
    vi.mocked(listLLMEndpoints).mockResolvedValue([savedEndpoint]);
    vi.mocked(testLLMEndpoint).mockResolvedValue({ ok: true, message: '连接成功' });
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    const testButton = await screen.findByRole('button', { name: '测试已保存连接' });
    expect(testButton).toHaveAttribute('title', expect.stringContaining('表单未保存修改不参与'));

    fireEvent.click(testButton);
    await waitFor(() => expect(screen.getByText('连接成功')).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText('Base URL*'), {
      target: { value: 'https://unsaved.example.com/v1' },
    });

    expect(screen.queryByText('连接成功')).not.toBeInTheDocument();
    expect(testLLMEndpoint).toHaveBeenCalledWith(7);
  });

  it('does not report a saved endpoint as failed when only account refresh fails', async () => {
    vi.mocked(createLLMEndpoint).mockResolvedValue(savedEndpoint);
    vi.mocked(fetchMe).mockRejectedValue(new Error('account refresh unavailable'));
    render(<ApiKeySettingsModal open onClose={vi.fn()} />);
    await screen.findByRole('button', { name: 'Anthropic Claude' });
    fireEvent.click(screen.getByRole('button', { name: 'Anthropic Claude' }));
    fireEvent.change(screen.getByLabelText('API Key*'), { target: { value: 'test-key' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));

    await waitFor(() => expect(createLLMEndpoint).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('已保存'));
    expect(toast.error).toHaveBeenCalledWith(
      '端点已保存，但账号状态刷新失败', expect.any(Object),
    );
    expect(toast.error).not.toHaveBeenCalledWith('保存失败', expect.anything());
  });
});
