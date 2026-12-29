/**
 * 作品书架逻辑 hook：故事列表 + 新建/编辑/删除/导出/封面等全部操作与弹窗。
 *
 * 首页（HomePage）与写作页（WriteHubPage）共用同一套书架：
 * 所有状态、handler、弹窗（新建/导入/改名/删除确认/封面上传）都在这里，
 * 调用方只负责布局和 onSelectStory 跳转。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  listStories,
  createStory,
  updateStory,
  deleteStory,
  exportStory,
  exportStoryAsMarkdown,
  exportStoryAsTxt,
  uploadStoryCover,
  type CreateStoryPayload,
  type Story,
} from '../lib/api';
import { LS_KEYS, lsSetJSON } from '../lib/persist';
import type { InterviewBrief } from '../lib/plan/interviewBrief';
import NewStoryDialog from '../components/NewStoryDialog';
import ImportNovelDialog from '../components/ImportNovelDialog';
import RestoreBackupDialog from '../components/RestoreBackupDialog';
import TrashDialog from '../components/homePage/TrashDialog';
import ConfirmDialog from '../components/ConfirmDialog';
import { EditTitleModal } from '../components/homePage/Bookshelf';

export function useStoryShelf(
  onSelectStory: (s: Story) => void,
  onPlanFromInterview?: (brief: InterviewBrief) => void,
) {
  const [stories, setStories] = useState<Story[]>([]);
  const [loading, setLoading] = useState(true);
  const [showNew, setShowNew] = useState<'long' | 'short' | null>(null);
  const [showImportNovel, setShowImportNovel] = useState(false);
  const [showRestoreBackup, setShowRestoreBackup] = useState(false);
  const [showTrash, setShowTrash] = useState(false);
  const [editing, setEditing] = useState<Story | null>(null);
  const [exportingId, setExportingId] = useState<number | null>(null);
  const [uploadingCover, setUploadingCover] = useState<number | null>(null);
  const [pendingDeleteStoryId, setPendingDeleteStoryId] = useState<number | null>(null);
  const coverFileRef = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    const list = await listStories();
    setStories(list);
    return list;
  }, []);

  const handlePlan = useCallback(
    (brief: InterviewBrief) => {
      if (!onPlanFromInterview) {
        toast.error('规划入口未配置，请刷新页面后重试');
        return;
      }
      onPlanFromInterview(brief);
    },
    [onPlanFromInterview],
  );

  const handleDirectCreate = useCallback(
    async (payload: CreateStoryPayload) => {
      const created = await createStory(payload);
      if (created.planning_task_id) {
        lsSetJSON(LS_KEYS.pendingPlanning, {
          storyId: created.id,
          planningTaskId: created.planning_task_id,
        });
      }
      setStories((prev) => [created, ...prev.filter((item) => item.id !== created.id)]);
      setShowNew(null);
      toast.success(`《${created.title}》已建好`, {
        description: '已进入第 1 章写作页；可直接手写，也可随时让懒懒在右侧陪写。',
      });
      onSelectStory(created);
    },
    [onSelectStory],
  );

  useEffect(() => {
    reload()
      .catch(() => {
        toast.error('作品列表加载失败', { description: '请检查后端服务是否在运行' });
      })
      .finally(() => setLoading(false));
  }, [reload]);

  const handleEdit = useCallback(async (id: number, title: string, desc: string) => {
    const updated = await updateStory(id, { title, description: desc });
    setStories((prev) => prev.map((s) => (s.id === id ? updated : s)));
  }, []);

  const confirmDeleteStory = useCallback(async () => {
    if (!pendingDeleteStoryId) return;
    const storyId = pendingDeleteStoryId;
    setPendingDeleteStoryId(null);
    // 乐观移除
    setStories((prev) => prev.filter((s) => s.id !== storyId));
    try {
      const result = await deleteStory(storyId);
      if (result.ok) {
        toast.success('已移入回收站', { description: '需要时可从写作页的「回收站」恢复。' });
      } else {
        throw new Error('删除未完成，请重试');
      }
    } catch (err: unknown) {
      toast.error('删除失败', { description: err instanceof Error ? err.message : '未知错误' });
      try {
        const list = await listStories();
        setStories(list);
      } catch { /* ignore */ }
    }
  }, [pendingDeleteStoryId]);

  const handleExport = useCallback(async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStory(s);
    } catch (err: unknown) {
      toast.error('导出失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setExportingId(null);
    }
  }, []);

  const handleExportMd = useCallback(async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStoryAsMarkdown(s);
    } catch (err: unknown) {
      toast.error('导出 Markdown 失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setExportingId(null);
    }
  }, []);

  const handleExportTxt = useCallback(async (s: Story) => {
    setExportingId(s.id);
    try {
      await exportStoryAsTxt(s);
    } catch (err: unknown) {
      toast.error('导出纯文本失败', { description: err instanceof Error ? err.message : '未知错误' });
    } finally {
      setExportingId(null);
    }
  }, []);

  const handleCoverFile = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      e.target.value = '';
      if (!file || uploadingCover === null) return;
      const storyId = uploadingCover;
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const b64 = (reader.result as string).split(',')[1];
          const { cover_image: coverPath } = await uploadStoryCover(storyId, b64);
          setStories((prev) =>
            prev.map((s) => (s.id === storyId ? { ...s, cover_image: coverPath } : s)),
          );
        } catch (err: unknown) {
          toast.error('上传封面失败', { description: err instanceof Error ? err.message : '未知错误' });
        } finally {
          setUploadingCover(null);
        }
      };
      reader.onerror = () => {
        toast.error('读取封面文件失败');
        setUploadingCover(null);
      };
      reader.readAsDataURL(file);
    },
    [uploadingCover],
  );

  const dialogs = (
    <>
      <input
        ref={coverFileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={handleCoverFile}
      />
      <NewStoryDialog
        open={showNew !== null}
        lengthType={showNew === 'short' ? 'short' : 'long'}
        onClose={() => setShowNew(null)}
        onPlan={handlePlan}
        onDirectCreate={handleDirectCreate}
      />
      <ImportNovelDialog
        open={showImportNovel}
        onClose={() => setShowImportNovel(false)}
        onImported={(story) => {
          setStories((prev) => [story, ...prev.filter((item) => item.id !== story.id)]);
          onSelectStory(story);
        }}
      />
      {showRestoreBackup && <RestoreBackupDialog
        onClose={() => setShowRestoreBackup(false)}
        onRestored={(story) => {
          setStories((prev) => [story, ...prev]);
          toast.success('作品备份已恢复');
          onSelectStory(story);
        }}
      />}
      <TrashDialog
        open={showTrash}
        onClose={() => setShowTrash(false)}
        onRestored={(story) => setStories((prev) => [story, ...prev.filter((s) => s.id !== story.id)])}
      />
      <EditTitleModal story={editing} onClose={() => setEditing(null)} onSave={handleEdit} />
      <ConfirmDialog
        open={Boolean(pendingDeleteStoryId)}
        title="移入回收站"
        message="作品会从书架移入回收站，章节和设定都保留，可随时恢复。要彻底删除请在回收站里操作。"
        confirmText="移入回收站"
        danger
        onConfirm={confirmDeleteStory}
        onCancel={() => setPendingDeleteStoryId(null)}
      />
    </>
  );

  return {
    stories,
    loading,
    reload,
    exportingId,
    dialogs,
    openNew: (lengthType: 'long' | 'short' = 'long') => setShowNew(lengthType),
    openImport: () => setShowImportNovel(true),
    openRestore: () => setShowRestoreBackup(true),
    openTrash: () => setShowTrash(true),
    onEdit: setEditing,
    onDelete: (id: number) => setPendingDeleteStoryId(id),
    onExport: handleExport,
    onExportMd: handleExportMd,
    onExportTxt: handleExportTxt,
    onCover: (id: number) => {
      setUploadingCover(id);
      toast.info("请选择封面图片，取消选择会保留原封面");
      coverFileRef.current?.click();
    },
  };
}
