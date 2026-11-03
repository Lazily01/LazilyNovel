import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AssistantChatPanel from '../AssistantChatPanel';
import { listLLMEndpoints } from '../../../lib/api';
import {
  createConversation,
  deleteConversation,
  getConversation,
  getLatestConversationTurn,
  listConversations,
  startConversationTurn,
  streamConversationTurn,
  streamConversationTurnLive,
  type ConversationTurn,
} from '../../../lib/api/conversations';

vi.mock('../../../lib/api', () => ({ listLLMEndpoints: vi.fn() }));
vi.mock('../../../lib/api/conversations', () => ({
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  getConversation: vi.fn(),
  getLatestConversationTurn: vi.fn(),
  listConversations: vi.fn(),
  startConversationTurn: vi.fn(),
  stopConversationTurn: vi.fn(),
  streamConversationTurn: vi.fn(),
  streamConversationTurnLive: vi.fn(),
  isActiveConversationTurn: (turn: ConversationTurn) => turn.status === 'running',
}));
vi.mock('../StyleTemplateModal', () => ({ default: ({ onClose }: { onClose: () => void }) => <div role="dialog" aria-label="文风模板"><button onClick={onClose}>关闭模板</button></div> }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

const turn: ConversationTurn = {
  id: 7, conversation_id: 5, request_id: 'test', content: '你好呢',
  status: 'running', stop_requested: false, reply: '', chapter_preview: '',
  tool_events: [], suggest_save: false, error: null,
  created_at: '', updated_at: '',
};

async function openChat() {
  render(<AssistantChatPanel storyId={131} currentChapterNumber={3} />);
  await waitFor(() => expect(getLatestConversationTurn).toHaveBeenCalledWith(5));
  return screen.getByRole('textbox', { name: '给懒懒的消息' });
}

describe('对话发送后的输入草稿', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(listLLMEndpoints).mockResolvedValue([]);
    vi.mocked(listConversations).mockResolvedValue([
      { id: 5, story_id: 131, title: '初章启幕', message_count: 0, created_at: '', updated_at: '' },
    ]);
    vi.mocked(getConversation).mockResolvedValue({ id: 5, story_id: 131, title: '初章启幕', messages: [] });
    vi.mocked(createConversation).mockResolvedValue({
      id: 9, story_id: 131, title: '新对话', message_count: 0, created_at: '', updated_at: '',
    });
    vi.mocked(deleteConversation).mockResolvedValue({ ok: true });
    vi.mocked(getLatestConversationTurn).mockResolvedValue(null);
    vi.mocked(streamConversationTurnLive).mockImplementation((async function* (
      turn: ConversationTurn,
      signal: AbortSignal,
      onConnectionChange?: (reconnecting: boolean) => void,
    ) {
      yield* streamConversationTurn(turn, signal, onConnectionChange);
    }) as never);
  });

  it('可以打开历史对话并新建对话', async () => {
    await openChat();

    fireEvent.click(screen.getByRole('button', { name: /初章启幕/ }));
    expect(screen.getByRole('menu', { name: '历史对话' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /初章启幕/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '新对话' }));
    await waitFor(() => expect(createConversation).toHaveBeenCalledWith(131));
    expect(screen.getAllByRole('button', { name: /新对话/ }).length).toBeGreaterThan(0);
  });

  it('空状态提供三个扁形动作按钮，并可直接发起任务', async () => {
    vi.mocked(startConversationTurn).mockResolvedValue(turn);
    vi.mocked(streamConversationTurnLive).mockImplementation(async function* () {
      yield { event: 'done', data: '收到' };
    } as never);
    await openChat();

    expect(screen.getByRole('button', { name: '总结本章' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '梳理人物' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '续写下一段' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '总结本章' }));
    await waitFor(() => expect(startConversationTurn).toHaveBeenCalledWith(
      5,
      '总结这一章的内容、主要冲突和结尾钩子。',
      expect.any(Object),
      expect.any(String),
      expect.any(AbortSignal),
    ));
  });

  it('历史对话二次确认后可以删除', async () => {
    await openChat();
    fireEvent.click(screen.getByRole('button', { name: /初章启幕/ }));

    const remove = screen.getByRole('button', { name: '删除对话：初章启幕' });
    fireEvent.click(remove);
    fireEvent.click(screen.getByRole('button', { name: '确认删除对话' }));

    await waitFor(() => expect(deleteConversation).toHaveBeenCalledWith(5));
    expect(screen.queryByRole('menuitem', { name: /初章启幕/ })).not.toBeInTheDocument();
  });

  it.each(['button', 'enter'])('通过 %s 发送后，在回复完成前清空输入框', async (method) => {
    let acceptMessage!: (value: ConversationTurn) => void;
    let finishReply!: () => void;
    const accepted = new Promise<ConversationTurn>((resolve) => { acceptMessage = resolve; });
    const replyReady = new Promise<void>((resolve) => { finishReply = resolve; });
    vi.mocked(startConversationTurn).mockReturnValue(accepted);
    vi.mocked(streamConversationTurn).mockImplementation(async function* () {
      await replyReady;
      yield { event: 'done', data: '收到' };
    });
    const input = await openChat();
    fireEvent.change(input, { target: { value: '你好呢' } });
    if (method === 'button') fireEvent.click(screen.getByRole('button', { name: '发送给懒懒' }));
    else fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(startConversationTurn).toHaveBeenCalledTimes(1));
    expect(input).toHaveValue('你好呢');

    await act(async () => { acceptMessage(turn); });
    await waitFor(() => expect(input).toHaveValue(''));
    expect(screen.getByText('你好呢')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '停止回复' })).toBeInTheDocument();

    await act(async () => { finishReply(); });
    await waitFor(() => expect(input).not.toBeDisabled());
  });

  it('服务端没有接收消息时保留输入，方便重试', async () => {
    vi.mocked(startConversationTurn).mockRejectedValue(Object.assign(new Error('请求失败'), { status: 400 }));
    const input = await openChat();
    fireEvent.change(input, { target: { value: '不要丢掉这段文字' } });
    fireEvent.click(screen.getByRole('button', { name: '发送给懒懒' }));

    await screen.findByText('（AI 回复失败）');
    expect(input).toHaveValue('不要丢掉这段文字');
    expect(input).not.toBeDisabled();
    expect(streamConversationTurn).not.toHaveBeenCalled();
  });

  it('仍通过提示词按钮打开原有模板弹窗', async () => {
    await openChat();
    fireEvent.click(screen.getByRole('button', { name: '选择文风模板' }));
    expect(screen.getByRole('dialog', { name: '文风模板' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关闭模板' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('模型菜单与实际发送路由保持一致', async () => {
    const base = { kind: 'text' as const, base_url: 'https://example.test/v1', is_active: false, sort_order: 0, api_key_masked: '', created_at: '', updated_at: '', extraction_mode: 'auto', protocol: 'openai' as const, max_output_tokens: null, capabilities: null };
    vi.mocked(listLLMEndpoints).mockResolvedValue([
      { ...base, id: 10, name: '基础模型', model: 'deepseek-chat' },
      { ...base, id: 20, name: '高级模型', model: 'kimi-k2' },
    ]);
    vi.mocked(startConversationTurn).mockRejectedValue(Object.assign(new Error('测试拒绝'), { status: 400 }));
    const input = await openChat();
    fireEvent.click(await screen.findByRole('button', { name: '对话模型：基础模型 · deepseek-chat' }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: /高级模型/ }));
    expect(await screen.findByRole('button', { name: '对话模型：高级模型 · kimi-k2' })).toBeInTheDocument();
    fireEvent.change(input, { target: { value: '请讨论人物' } });
    fireEvent.click(screen.getByRole('button', { name: '发送给懒懒' }));
    await waitFor(() => expect(startConversationTurn).toHaveBeenCalledWith(5, '请讨论人物', expect.objectContaining({ endpointId: 20 }), expect.any(String), expect.any(AbortSignal)));
  });
});
