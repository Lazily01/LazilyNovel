/**
 * 章节资源管理 hook。封装角色设定、参考图、设定组的加载与保存。
 *
 * 职责：
 * - 加载章节级角色设定 / 参考图 / 设定组
 * - 切换设定组时的级联刷新
 * - 角色编辑保存
 * - 参考图上传删除
 * - 不与分镜/漫画生成逻辑耦合
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  getChapterCharacters,
  saveChapterCharacters,
  resetChapterCharacters,
  listChapterRefs,
  uploadChapterRef,
  deleteChapterRef,
  getChapterAssetGroup,
  setChapterAssetGroup,
  type Chapter,
  type CharacterSource,
  type RefSource,
  type RefImage,
  type AssetGroup,
} from '../lib/api';
import { errorMessage } from '../lib/errors';

interface UseChapterAssetsReturn {
  charText: string;
  charSource: CharacterSource;
  charEditing: boolean;
  charDraft: string;
  charSaving: boolean;
  charExpanded: boolean;
  setCharExpanded: (v: boolean) => void;
  setCharDraft: (v: string) => void;
  startCharEdit: () => void;
  cancelCharEdit: () => void;
  saveCharDraft: () => Promise<void>;
  resetCharToGlobal: () => Promise<void>;
  refImages: RefImage[];
  refSource: RefSource;
  refMax: number;
  refUploading: boolean;
  setRefUploading: (v: boolean) => void;
  uploadRef: (b64: string) => Promise<void>;
  removeRef: (filename: string) => Promise<void>;
  assetGroups: AssetGroup[];
  selectedAssetGroupId: number | null;
  assetGroupSaving: boolean;
  selectAssetGroup: (value: string) => Promise<void>;
  resetAll: () => void;
}

export function useChapterAssets(chapter: Chapter | null): UseChapterAssetsReturn {
  const [charText, setCharText] = useState('');
  const [charSource, setCharSource] = useState<CharacterSource>('none');
  const [charEditing, setCharEditing] = useState(false);
  const [charDraft, setCharDraft] = useState('');
  const [charSaving, setCharSaving] = useState(false);
  const [charExpanded, setCharExpanded] = useState(false);
  const [refImages, setRefImages] = useState<RefImage[]>([]);
  const [refSource, setRefSource] = useState<RefSource>('none');
  const [refMax, setRefMax] = useState(4);
  const [refUploading, setRefUploading] = useState(false);
  const [assetGroups, setAssetGroups] = useState<AssetGroup[]>([]);
  const [selectedAssetGroupId, setSelectedAssetGroupId] = useState<number | null>(null);
  const [assetGroupSaving, setAssetGroupSaving] = useState(false);

  const chapterLoadRequestRef = useRef(0);

  const resetAll = useCallback(() => {
    setCharText('');
    setCharSource('none');
    setCharEditing(false);
    setCharExpanded(false);
    setRefImages([]);
    setRefSource('none');
    setAssetGroups([]);
    setSelectedAssetGroupId(null);
    setAssetGroupSaving(false);
  }, []);

  // 切换章节时重新加载
  useEffect(() => {
    const requestId = ++chapterLoadRequestRef.current;
    resetAll();

    if (chapter) {
      getChapterAssetGroup(chapter.id).then((r) => {
        if (chapterLoadRequestRef.current !== requestId) return;
        setAssetGroups(r.groups);
        setSelectedAssetGroupId(r.selected_group_id ?? null);
      }).catch(() => {});
      listChapterRefs(chapter.id).then((r) => {
        if (chapterLoadRequestRef.current !== requestId) return;
        setRefImages(r.images);
        setRefSource(r.source ?? (r.images.length ? 'chapter' : 'none'));
        setRefMax(r.max);
      }).catch(() => {});
      getChapterCharacters(chapter.id).then((r) => {
        if (chapterLoadRequestRef.current !== requestId) return;
        setCharText(r.characters || '');
        setCharSource(r.source);
      }).catch(() => {});
    }
  }, [chapter?.id]);

  // 刷新角色和参考图（设定组切换后）
  const refreshAfterAssetChange = useCallback(async (chapterId: number) => {
    const [chars, refs] = await Promise.all([
      getChapterCharacters(chapterId),
      listChapterRefs(chapterId),
    ]);
    setCharText(chars.characters || '');
    setCharSource(chars.source);
    setRefImages(refs.images);
    setRefSource(refs.source ?? (refs.images.length ? 'chapter' : 'none'));
    setRefMax(refs.max);
  }, []);

  // ── 角色编辑 ──
  const startCharEdit = useCallback(() => {
    setCharDraft(charText || '');
    setCharEditing(true);
  }, [charText]);

  const cancelCharEdit = useCallback(() => setCharEditing(false), []);

  const saveCharDraft = useCallback(async () => {
    if (!chapter) return;
    setCharSaving(true);
    try {
      await saveChapterCharacters(chapter.id, charDraft);
      setCharText(charDraft);
      setCharSource('chapter');
      setCharEditing(false);
    } catch (err: unknown) {
      // M28：保存失败给反馈（原无 catch，用户看不到错误，可能误以为保存成功后丢失草稿）
      toast.error('角色设定保存失败', { description: errorMessage(err, '请稍后重试') });
    } finally {
      setCharSaving(false);
    }
  }, [chapter, charDraft]);

  const resetCharToGlobal = useCallback(async () => {
    if (!chapter) return;
    try {
      await resetChapterCharacters(chapter.id);
      const r = await getChapterCharacters(chapter.id);
      setCharText(r.characters || '');
      setCharSource(r.source);
    } catch { /* ignore */ }
  }, [chapter]);

  // ── 参考图管理 ──
  const uploadRef = useCallback(async (b64: string) => {
    if (!chapter) return;
    const r = await uploadChapterRef(chapter.id, b64);
    setRefImages(r.images);
    setRefSource(r.source ?? 'chapter');
    setRefMax(r.max);
  }, [chapter]);

  const removeRef = useCallback(async (filename: string) => {
    if (!chapter) return;
    const r = await deleteChapterRef(chapter.id, filename);
    setRefImages(r.images);
    setRefSource(r.source ?? (r.images.length ? 'chapter' : 'none'));
    setRefMax(r.max);
  }, [chapter]);

  // ── 设定组切换 ──
  const selectAssetGroup = useCallback(async (value: string) => {
    if (!chapter) return;
    const nextGroupId = value === '' ? null : Number(value);
    const previous = selectedAssetGroupId;
    setSelectedAssetGroupId(nextGroupId);
    setAssetGroupSaving(true);
    try {
      const result = await setChapterAssetGroup(chapter.id, nextGroupId);
      setAssetGroups(result.groups);
      setSelectedAssetGroupId(result.selected_group_id ?? null);
      await refreshAfterAssetChange(chapter.id);
    } catch {
      setSelectedAssetGroupId(previous);
    } finally {
      setAssetGroupSaving(false);
    }
  }, [chapter, selectedAssetGroupId, refreshAfterAssetChange]);

  return {
    charText, charSource,
    charEditing, charDraft, charSaving, charExpanded,
    setCharExpanded, setCharDraft,
    startCharEdit, cancelCharEdit, saveCharDraft, resetCharToGlobal,
    refImages, refSource, refMax, refUploading, setRefUploading,
    uploadRef, removeRef,
    assetGroups, selectedAssetGroupId, assetGroupSaving,
    selectAssetGroup,
    resetAll,
  };
}
