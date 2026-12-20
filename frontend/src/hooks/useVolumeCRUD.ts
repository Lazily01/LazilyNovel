/**
 * 卷 CRUD hook。
 */
import { useCallback } from 'react';
import { toast } from 'sonner';
import {
  createVolume, updateVolume, deleteVolume,
  listChapters, listVolumes, reorderVolumes,
  type Volume,
  type Chapter,
  type Story,
} from '../lib/api';
import { errorMessage } from '../lib/errors';

interface ConfirmState {
  title?: string;
  message: React.ReactNode;
  confirmText?: string;
  danger?: boolean;
  onConfirm: () => void;
}

interface UseVolumeCRUDProps {
  story: Story | null;
  volumes: Volume[];
  setVolumes: (vols: Volume[] | ((prev: Volume[]) => Volume[])) => void;
  setChapters: (chs: Chapter[] | ((prev: Chapter[]) => Chapter[])) => void;
  setConfirm: (state: ConfirmState | null) => void;
}

export function useVolumeCRUD({ story, volumes, setVolumes, setChapters, setConfirm }: UseVolumeCRUDProps) {
  const handleCreateVolume = useCallback(async () => {
    if (!story) return;
    try {
      const v = await createVolume(story.id);
      setVolumes((prev) => [...prev, v]);
      // 空卷在目录树里不渲染（没有章节可分组），不给反馈作者会以为没点上
      // 而反复点击（2026-09-27 地毯式实测：连点 3 次静默建了 3 个空卷）
      toast.success(`已创建${v.title || '新卷'}（空卷暂不显示在目录树，新建章节后出现）`);
    } catch (err) {
      toast.error('新建卷失败', { description: errorMessage(err) });
    }
  }, [story, setVolumes]);

  const handleRenameVolume = useCallback(async (vol: Volume, title: string) => {
    try {
      const updated = await updateVolume(vol.id, title);
      setVolumes((prev) => prev.map((v) => (v.id === vol.id ? updated : v)));
    } catch (err) {
      toast.error('重命名失败', { description: errorMessage(err) });
    }
  }, [setVolumes]);

  const handleDeleteVolume = useCallback(async (vol: Volume) => {
    if (!story || volumes.length <= 1) {
      toast.warning('至少要保留一个卷');
      return;
    }
    setConfirm({
      title: '删除卷',
      message: `确定删除「${vol.title}」？该卷下的章节会被移到其它卷。`,
      confirmText: '删除',
      danger: true,
      onConfirm: async () => {
        setConfirm(null);
        try {
          await deleteVolume(vol.id);
          const [chs, vols] = await Promise.all([listChapters(story.id), listVolumes(story.id)]);
          setChapters(chs);
          setVolumes(vols);
        } catch (err) {
          toast.error('删除卷失败', { description: errorMessage(err) });
        }
      },
    });
  }, [story, volumes.length, setVolumes, setChapters, setConfirm]);

  const handleReorderVolumes = useCallback(async (next: Volume[]) => {
    if (!story) return;
    const previous = volumes;
    setVolumes(next);
    try {
      const updated = await reorderVolumes(
        story.id,
        next.map((volume, index) => ({ id: volume.id, volume_number: index + 1 })),
      );
      setVolumes(updated);
    } catch (err) {
      setVolumes(previous);
      toast.error('卷排序失败', { description: errorMessage(err) });
    }
  }, [story, volumes, setVolumes]);

  return { handleCreateVolume, handleRenameVolume, handleDeleteVolume, handleReorderVolumes };
}
