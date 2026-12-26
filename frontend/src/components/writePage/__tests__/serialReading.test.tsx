import { ChapterPlanCard } from '../ChapterPlan';
import PlanDraft from '../PlanDraft';
import { beforeEach, afterEach, it, expect, vi } from 'vitest';
import { render, fireEvent, screen, act } from '@testing-library/react';
import ChapterV2Panel from '../ChapterV2Panel';
import { resetAssistantStore } from '../assistantStore';
const state = vi.fn(),
  generate = vi.fn();
vi.mock('../../../lib/api/llmEndpoints', () => ({ listLLMEndpoints: async () => [] }));
vi.mock('../../../lib/api/chapterV2', async (orig) => ({
  ...(await orig()),
  getV2ChapterState: (...args: unknown[]) => state(...args),
  generateShortOutline: (...args: unknown[]) => generate(...args),
}));
beforeEach(() => {
  resetAssistantStore();
  localStorage.clear();
  state.mockResolvedValue({ chapter: 3, short_outline: [], guidance: '' });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
for (const complete of [true, false]) {
  it('正文提交须收到完成事件 done=' + complete, async () => {
    const commit = vi.fn();
    state.mockResolvedValueOnce({short_outline:[{id:'x',tag:'行动转折',text:'接上章'}]});
    vi.stubGlobal(
      'fetch',
      async () =>
        new Response(
          'event: delta\ndata: {"text":"半章"}\n\n' +
            (complete ? 'event: done\ndata: {"text":"完整一章"}\n\n' : ''),
          { headers: { 'Content-Type': 'text/event-stream' } },
        ),
    );
    render(<PlanDraft target={{storyId:1,chapterNumber:3,id:7,version:1,html:'<p>原文</p>',original:'原文'}}
      onAdopt={commit} onClose={vi.fn()} />);
    if (complete) {
      await screen.findByText('完整一章');
      expect(commit).not.toHaveBeenCalled();
      expect(screen.getByText('原文')).toBeVisible();
      fireEvent.click(screen.getByRole('button',{name:'采纳并替换正文'}));
      expect(commit).toHaveBeenCalledWith('完整一章');
    } else {
      await screen.findByRole('alert');
      expect(screen.getByRole('button',{name:'采纳并替换正文'})).toBeDisabled();
      expect(commit).not.toHaveBeenCalled();
    }
  });
}
it('空白章不继承补充要求', async () => {
  state.mockResolvedValueOnce({ chapter: 2, short_outline: [], guidance: '只在第二章出现' });
  generate.mockResolvedValue({ items: [] });
  const view = render(<ChapterPlanCard storyId={1} chapterNumber={2} />);
  await screen.findByDisplayValue('只在第二章出现');
  await act(async () => view.rerender(<ChapterPlanCard storyId={1} chapterNumber={3} />));
  await act(async () => fireEvent.click(screen.getByRole('button', { name: /生成细纲/ })));
  expect(generate).toHaveBeenCalledWith(1, 3, '');
});
it('丢弃其他章节迟到的细纲', async () => {
  let resolve!: (value: unknown) => void;
  generate.mockReturnValueOnce(new Promise((r) => (resolve = r)));
  const view = render(<ChapterPlanCard storyId={1} chapterNumber={2} />);
  fireEvent.click(await screen.findByRole('button', { name: /生成细纲/ }));
  await act(async () => view.rerender(<ChapterPlanCard storyId={1} chapterNumber={3} />));
  await act(async () => resolve({ items: [{ id: 'x', tag: '原目标', text: '上章的细纲' }] }));
  expect(screen.queryByText('上章的细纲')).toBeNull();
});

it('显示已保存的三章报告，切章后收起', async () => {
  state.mockResolvedValueOnce({
    chapter: 3,
    short_outline: [],
    guidance: '',
    reading_report: { start: 1, end: 3, sections: [{ title: '主线进展', lines: ['得到佣金'] }] },
  });
  const view = render(<ChapterV2Panel mode="review" storyId={1} chapterNumber={3} />);
  const trigger = await screen.findByText('三章连读体检');
  expect(trigger.closest('details')).not.toHaveAttribute('open');
  fireEvent.click(trigger);
  expect(screen.getByText('得到佣金')).toBeVisible();
  await act(async () => view.rerender(<ChapterV2Panel mode="review" storyId={1} chapterNumber={4} />));
  expect(screen.queryByText('三章连读体检')).toBeNull();
});

import { CharacterEditPanel } from '../CharacterPanels';
import { serializeCharacterDocument, parseCharacterDocument } from '../characterDocument';
it('角色动机可编辑、保存和重新打开', () => {
  const save = vi.fn();
  render(
    <CharacterEditPanel
      character={{ id: '1', name: '宁远', roleType: 'main', gender: '未知', tag: '', personality: '' }}
      saving={false}
      onBack={() => {}}
      onSave={save}
    />,
  );
  fireEvent.change(screen.getByLabelText('内部矛盾'), { target: { value: '想逃又舍不得' } });
  fireEvent.change(screen.getByLabelText('痛点经历与底线'), { target: { value: '不能失约' } });
  fireEvent.click(screen.getByRole('button', { name: '保存' }));
  const stored = serializeCharacterDocument([save.mock.calls[0][0]]);
  expect(parseCharacterDocument(stored).characters[0]).toMatchObject({
    innerConflict: '想逃又舍不得',
    painPoint: '不能失约',
  });
});
