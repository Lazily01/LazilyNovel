/**
 * 漫画生成流程 hook。封装 genStore 交互、SSE 流、中止逻辑。
 *
 * 职责：
 * - 管理生成状态（idle → generating-scenes → editing-scenes → generating-images）
 * - 管理分镜场景的编辑
 * - 管理单张重新生成
 * - 不与章节资产（角色/垫图/设定组）耦合
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  generateMangaStream,
  generateScenes,
  updateScenes,
  regenerateImage,
  getScenes,
  mangaImageUrl,
  getImageQuality,
  type Chapter,
  type MangaProgress,
  type ImageQuality,
} from '../api';
import { genStore, type GenImage } from '../genStore';

interface ImageItem {
  image_number: number;
  image_path: string;
  prompt: string;
}

type Phase = 'idle' | 'generating-scenes' | 'editing-scenes' | 'generating-images';
const DEFAULT_IMAGE_COUNT = 10;

interface UseMangaGenerationReturn {
  phase: Phase;
  setPhase: (p: Phase) => void;
  progress: { current: number; total: number };
  statusMsg: string;
  errorMsg: string;
  setErrorMsg: (msg: string) => void;
  images: ImageItem[];
  lightboxIdx: number;
  setLightboxIdx: (idx: number) => void;
  scenes: string[];
  setScenes: (s: string[]) => void;
  expandedScenes: Set<number>;
  toggleSceneExpanded: (idx: number) => void;
  editingIdx: number;
  setEditingIdx: (idx: number) => void;
  editText: string;
  setEditText: (t: string) => void;
  savingScenes: boolean;
  regenIdx: number;
  isLiveGenerating: boolean;
  liveProgress: { current: number; total: number };
  liveStatusMsg: string;
  liveErrorMsg: string;
  displayImages: ImageItem[];
  imageByNumber: Map<number, ImageItem>;
  imageIndexByNumber: Map<number, ImageItem>;
  gallerySlots: { image_number: number; scene: string; img?: ImageItem }[];
  lightboxImg: ImageItem | null;
  hasImages: boolean;
  imageQuality: ImageQuality;
  handleGenerateScenes: () => Promise<void>;
  handleAbortScenes: () => void;
  handleSceneEdit: (idx: number) => void;
  handleSceneSave: (idx: number) => void;
  handleSaveAllScenes: () => Promise<void>;
  handleGenerateImages: (imageCount: number) => Promise<void>;
  handleAbortManga: () => void;
  handleRegenImage: (imageNumber: number, imageCount: number) => Promise<void>;
  abortAll: () => void;
}

export function useMangaGeneration(
  chapter: Chapter | null,
  onChapterRefresh?: (chapterId: number) => void,
): UseMangaGenerationReturn {
  const [phase, setPhase] = useState<Phase>('idle');
  const [progress, setProgress] = useState({ current: 0, total: DEFAULT_IMAGE_COUNT });
  const [statusMsg, setStatusMsg] = useState('');
  const [images, setImages] = useState<ImageItem[]>([]);
  const [lightboxIdx, setLightboxIdx] = useState<number>(-1);
  const [errorMsg, setErrorMsg] = useState('');
  const [scenes, setScenes] = useState<string[]>([]);
  const [expandedScenes, setExpandedScenes] = useState<Set<number>>(() => new Set());
  const [editingIdx, setEditingIdx] = useState<number>(-1);
  const [editText, setEditText] = useState('');
  const [savingScenes, setSavingScenes] = useState(false);
  const [regenIdx, setRegenIdx] = useState<number>(-1);
  const [imageQuality] = useState<ImageQuality>(() => getImageQuality());

  const chapterLoadRequestRef = useRef(0);
  const sceneAbortRef = useRef<AbortController | null>(null);
  const mangaAbortRef = useRef<Map<number, AbortController>>(new Map());

  // 订阅 genStore
  const [, setStoreTick] = useState(0);
  useEffect(() => genStore.subscribe(() => setStoreTick((t) => t + 1)), []);
  const liveGen = chapter ? genStore.get(chapter.id) : undefined;
  const isLiveGenerating = !!(liveGen && liveGen.active);

  // 切换章节时重置 + 加载已有数据
  useEffect(() => {
    sceneAbortRef.current?.abort();
    sceneAbortRef.current = null;
    mangaAbortRef.current.forEach((c) => c.abort());
    mangaAbortRef.current.clear();
    const requestId = ++chapterLoadRequestRef.current;
    setImages([]);
    setPhase('idle');
    setProgress({ current: 0, total: DEFAULT_IMAGE_COUNT });
    setStatusMsg('');
    setErrorMsg('');
    setLightboxIdx(-1);
    setScenes([]);
    setExpandedScenes(new Set());
    setEditingIdx(-1);
    setRegenIdx(-1);

    if (chapter) {
      getScenes(chapter.id).then((s) => {
        if (chapterLoadRequestRef.current !== requestId) return;
        if (s.length > 0) {
          setScenes(s);
          setPhase('editing-scenes');
        }
      }).catch(() => {});
    }
  }, [chapter?.id]);

  const existingImages: ImageItem[] = useMemo(
    () =>
      chapter?.images.map((img) => ({
        image_number: img.image_number,
        image_path: img.image_path,
        prompt: img.prompt || '',
      })) ?? [],
    [chapter?.images],
  );

  const displayImages = isLiveGenerating
    ? liveGen!.images
    : images.length > 0
      ? images
      : existingImages;

  const imageByNumber = new Map(displayImages.map((img) => [img.image_number, img]));
  const imageIndexByNumber = new Map(displayImages.map((img, idx) => [img.image_number, idx]));
  const gallerySlots = scenes.length > 0
    ? scenes.map((scene, idx) => ({
        image_number: idx + 1,
        scene,
        img: imageByNumber.get(idx + 1),
      }))
    : displayImages.map((img) => ({
        image_number: img.image_number,
        scene: img.prompt || '',
        img,
      }));
  const lightboxImg = lightboxIdx >= 0 ? displayImages[lightboxIdx] : null;
  const hasImages = displayImages.length > 0;

  const liveProgress = isLiveGenerating
    ? { current: liveGen!.current, total: liveGen!.total }
    : progress;
  const liveStatusMsg = isLiveGenerating ? liveGen!.statusMsg : statusMsg;
  const liveErrorMsg = liveGen?.errorMsg || errorMsg;

  // ── 分镜生成 ──
  const handleGenerateScenes = useCallback(async () => {
    if (!chapter) return;
    setPhase('generating-scenes');
    setErrorMsg('');
    const controller = new AbortController();
    sceneAbortRef.current = controller;
    const requestId = chapterLoadRequestRef.current;
    const hadScenes = scenes.length > 0;
    try {
      const result = await generateScenes(chapter.id, controller.signal);
      if (chapterLoadRequestRef.current !== requestId) return;
      setScenes(result);
      setPhase('editing-scenes');
    } catch (err: any) {
      if (chapterLoadRequestRef.current !== requestId) return;
      if (err.name !== 'AbortError') setErrorMsg(err.message);
      setPhase(hadScenes ? 'editing-scenes' : 'idle');
    } finally {
      if (sceneAbortRef.current === controller) sceneAbortRef.current = null;
    }
  }, [chapter, scenes.length]);

  const handleAbortScenes = useCallback(() => {
    sceneAbortRef.current?.abort();
    sceneAbortRef.current = null;
  }, []);

  // ── 分镜编辑 ──
  const handleSceneEdit = useCallback((idx: number) => {
    setEditingIdx(idx);
    setEditText(scenes[idx]);
  }, [scenes]);

  const handleSceneSave = useCallback((idx: number) => {
    const updated = [...scenes];
    updated[idx] = editText;
    setScenes(updated);
    setEditingIdx(-1);
  }, [scenes, editText]);

  const toggleSceneExpanded = useCallback((idx: number) => {
    setExpandedScenes((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  }, []);

  const handleSaveAllScenes = useCallback(async () => {
    if (!chapter) return;
    setSavingScenes(true);
    try {
      await updateScenes(chapter.id, scenes);
    } catch (err: any) {
      setErrorMsg(err.message);
    } finally {
      setSavingScenes(false);
    }
  }, [chapter, scenes]);

  // ── 漫画生成（SSE 流式） ──
  const handleGenerateImages = useCallback(async (imageCount: number) => {
    if (!chapter) return;
    if (genStore.get(chapter.id)?.active) return;
    try {
      await updateScenes(chapter.id, scenes);
    } catch (err: any) {
      setErrorMsg(`保存分镜失败: ${err.message}`);
      return;
    }
    setImages([]);
    setErrorMsg('');
    const targetId = chapter.id;
    genStore.start(targetId, imageCount);

    const controller = generateMangaStream(targetId, (event: MangaProgress) => {
      switch (event.type) {
        case 'status':
          genStore.patch(targetId, { statusMsg: event.data.message });
          break;
        case 'progress':
          genStore.patch(targetId, {
            current: event.data.current,
            total: event.data.total,
            statusMsg: `正在生成第 ${event.data.current}/${event.data.total} 张漫画…`,
          });
          break;
        case 'image':
          genStore.pushImage(targetId, {
            image_number: event.data.image_number,
            image_path: event.data.image_path,
            prompt: event.data.prompt,
          });
          if (event.data.image_number >= event.data.total) {
            mangaAbortRef.current.delete(targetId);
            genStore.finish(targetId);
            onChapterRefresh?.(targetId);
            setTimeout(() => genStore.clear(targetId), 800);
          }
          break;
        case 'done':
          mangaAbortRef.current.delete(targetId);
          genStore.finish(targetId);
          onChapterRefresh?.(targetId);
          setTimeout(() => genStore.clear(targetId), 800);
          break;
        case 'error':
          mangaAbortRef.current.delete(targetId);
          genStore.finish(targetId, event.data.error || '未知错误');
          break;
      }
    });
    mangaAbortRef.current.set(targetId, controller);
  }, [chapter, scenes, onChapterRefresh]);

  const handleAbortManga = useCallback(() => {
    if (!chapter) return;
    const targetId = chapter.id;
    const state = genStore.get(targetId);
    mangaAbortRef.current.get(targetId)?.abort();
    mangaAbortRef.current.delete(targetId);
    if (state?.images.length) setImages(state.images);
    genStore.finish(targetId, '已中止生成');
    setTimeout(() => onChapterRefresh?.(targetId), 700);
  }, [chapter, onChapterRefresh]);

  // ── 单张重新生成 ──
  const handleRegenImage = useCallback(async (imageNumber: number, imageCount: number) => {
    if (!chapter) return;
    const prompt = scenes[imageNumber - 1];
    if (!prompt) return;
    setRegenIdx(imageNumber);
    setErrorMsg('');
    try {
      await updateScenes(chapter.id, scenes);
      const result = await regenerateImage(chapter.id, imageNumber, prompt, { quality: imageQuality });
      const newItem: ImageItem = {
        image_number: result.image_number,
        image_path: result.image_path,
        prompt: result.prompt,
      };
      setImages((prev) => {
        const updated = prev.length > 0 ? [...prev] : [...existingImages];
        const idx = updated.findIndex((i) => i.image_number === imageNumber);
        if (idx >= 0) updated[idx] = newItem;
        else updated.push(newItem);
        return updated.sort((a, b) => a.image_number - b.image_number);
      });
    } catch (err: any) {
      setErrorMsg(`第${imageNumber}张重新生成失败: ${err.message}`);
    } finally {
      setRegenIdx(-1);
    }
  }, [chapter, scenes, imageQuality, existingImages]);

  // 清理
  const abortAll = useCallback(() => {
    sceneAbortRef.current?.abort();
    mangaAbortRef.current.forEach((c) => c.abort());
    mangaAbortRef.current.clear();
  }, []);

  return {
    phase, setPhase,
    progress, statusMsg,
    errorMsg, setErrorMsg,
    images, lightboxIdx, setLightboxIdx,
    scenes, setScenes,
    expandedScenes, toggleSceneExpanded,
    editingIdx, setEditingIdx,
    editText, setEditText,
    savingScenes,
    regenIdx,
    isLiveGenerating,
    liveProgress, liveStatusMsg, liveErrorMsg,
    displayImages, imageByNumber, imageIndexByNumber,
    gallerySlots, lightboxImg,
    hasImages,
    imageQuality,
    handleGenerateScenes, handleAbortScenes,
    handleSceneEdit, handleSceneSave,
    handleSaveAllScenes,
    handleGenerateImages, handleAbortManga,
    handleRegenImage,
    abortAll,
  };
}
