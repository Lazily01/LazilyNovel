import { act, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import CharacterSnapshotPopover from '../CharacterSnapshotPopover';
import { getCharacterSnapshot, type CharacterSnapshot } from '../../../lib/api/stories';

vi.mock('../../../lib/api/stories', async (original) => ({
  ...await original<typeof import('../../../lib/api/stories')>(), getCharacterSnapshot: vi.fn(),
}));

it('同人物切回旧章时丢弃迟到的未来章快照', async () => {
  let finishFuture!: (data: CharacterSnapshot) => void;
  vi.mocked(getCharacterSnapshot).mockImplementation((_story, _name, chapter) => chapter === 10
    ? new Promise((resolve) => { finishFuture = resolve; })
    : Promise.resolve({ name: '宁安', last_chapter: 3, last_appearance: '第3章仍在住院', relationships: [], key_events: [], pending_foreshadowing: [] }));
  const view = render(<CharacterSnapshotPopover storyId={1} name="宁安" chapterNumber={10} onClose={vi.fn()} />);
  await waitFor(() => expect(getCharacterSnapshot).toHaveBeenCalledWith(1, '宁安', 10));
  view.rerender(<CharacterSnapshotPopover storyId={1} name="宁安" chapterNumber={3} onClose={vi.fn()} />);
  await screen.findByText('第3章仍在住院');
  await act(async () => { finishFuture({ name: '宁安', last_chapter: 10, last_appearance: '第10章已经出院', relationships: [], key_events: [], pending_foreshadowing: [] }); });
  expect(screen.queryByText('第10章已经出院')).not.toBeInTheDocument();
  expect(screen.getByText('第3章仍在住院')).toBeInTheDocument();
});
