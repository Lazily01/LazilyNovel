/**
 * 漫画工坊（实验室）：分镜提取 → 分镜编辑 → 流式出图 → 画廊 / 单张重绘。
 *
 * 后端能力（routers/manga.py + services/manga_jobs.py）：
 * - POST /api/chapters/{id}/generate-scenes  聊天记录 → N 个分镜描述
 * - GET/PUT /api/chapters/{id}/scenes        分镜读取 / 保存
 * - POST /api/chapters/{id}/generate-manga-stream  SSE 流式出图
 * - POST /api/chapters/{id}/regenerate-image/{n}   单张重绘
 * 角色一致性由后端 load_characters + 参考图自动注入，前端无需处理。
 */
import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Download, ImageIcon, Loader2, Pencil, RefreshCw, Square, X, Check } from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import { listStories, type Story } from '../../lib/api/stories';
import { listChapters, getColorMode, setColorMode, getImageCount, setImageCount, type Chapter, type ColorMode } from '../../lib/api/chapters';
import {
  ALLOWED_IMAGE_COUNTS,
  DEFAULT_IMAGE_COUNT,
  generateScenes,
  getScenes,
  updateScenes,
  generateMangaStream,
  regenerateImage,
  mangaImageUrl,
  type MangaImage,
} from '../../lib/api/manga';
import StoryPicker from './StoryPicker';

type Phase = 'idle' | 'loading-scenes' | 'scenes' | 'gen-scenes' | 'generating' | 'gallery';

interface Props {
  onBack: () => void;
}

export default function MangaWorkshop({ onBack }: Props) {
  const [stories, setStories] = useState<Story[]>([]);
  const [storyId, setStoryId] = useState<number | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [chapterId, setChapterId] = useState<number | null>(null);

  const [phase, setPhase] = useState<Phase>('idle');
  const [scenes, setScenes] = useState<string[]>([]);
  const [images, setImages] = useState<MangaImage[]>([]);
  const [colorMode, setColorModeState] = useState<ColorMode>('bw');
  const [imageCount, setImageCountState] = useState(DEFAULT_IMAGE_COUNT);
  const [progress, setProgress] = useState<{ current: number; total: number; prompt?: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [editingIdx, setEditingIdx] = useState(-1);
  const [editText, setEditText] = useState('');
  const [savingScenes, setSavingScenes] = useState(false);

  const [lightboxIdx, setLightboxIdx] = useState(-1);
  const [regenerating, setRegenerating] = useState<number | null>(null);
  const [regenerateText, setRegenerateText] = useState('');

  const abortRef = useRef<AbortController | null>(null);

  // ── 作品列表 ──
  useEffect(() => {
    listStories().then(setStories).catch(() => toast.error('加载作品列表失败'));
  }, []);

  // ── 章节列表 ──
  useEffect(() => {
    if (!storyId) return;
    setChapterId(null);
    listChapters(storyId).then(setChapters).catch(() => toast.error('加载章节列表失败'));
  }, [storyId]);

  // ── 章节切换：加载分镜 / 颜色 / 张数 ──
  useEffect(() => {
    if (!chapterId) return;
    let cancelled = false;
    setPhase('loading-scenes');
    setError(null);
    setImages([]);
    setScenes([]);
    Promise.all([
      getScenes(chapterId).catch(() => ({ scenes: [] })),
      getColorMode(chapterId).catch(() => ({ color_mode: 'bw' as ColorMode })),
      getImageCount(chapterId).catch(() => ({ image_count: DEFAULT_IMAGE_COUNT })),
    ]).then(([s, c, n]) => {
      if (cancelled) return;
      setScenes(s.scenes ?? []);
      setColorModeState(c.color_mode ?? 'bw');
      setImageCountState(n.image_count ?? DEFAULT_IMAGE_COUNT);
      setPhase('scenes');
    });
    return () => {
      cancelled = true;
    };
  }, [chapterId]);

  // ── 分镜生成 ──
  const handleGenerateScenes = async () => {
    if (!chapterId) return;
    setPhase('gen-scenes');
    setError(null);
    try {
      const res = await generateScenes(chapterId);
      if (res.cancelled) {
        setPhase('scenes');
        return;
      }
      const s = res.scenes ?? [];
      setScenes(s);
      toast.success(`已提取 ${s.length} 个分镜`);
      setPhase('scenes');
    } catch (err) {
      setError(errorMessage(err, '分镜提取失败'));
      setPhase('scenes');
    }
  };

  // ── 分镜编辑 ──
  const startEdit = (idx: number) => {
    setEditingIdx(idx);
    setEditText(scenes[idx]);
  };

  const saveEdit = (idx: number) => {
    const next = [...scenes];
    next[idx] = editText.trim();
    if (!next[idx]) return;
    setScenes(next);
    setEditingIdx(-1);
    void saveAllScenes(next);
  };

  const saveAllScenes = async (list: string[]) => {
    if (!chapterId || savingScenes) return;
    setSavingScenes(true);
    try {
      await updateScenes(chapterId, list);
      toast.success('分镜已保存');
    } catch (err) {
      toast.error(errorMessage(err, '分镜保存失败'));
    } finally {
      setSavingScenes(false);
    }
  };

  const handleChangeImageCount = async (count: number) => {
    if (!chapterId) return;
    const prev = imageCount;
    setImageCountState(count);
    try {
      await setImageCount(chapterId, count);
      setScenes([]);
      setImages([]);
    } catch (err) {
      setImageCountState(prev);
      toast.error(errorMessage(err, '保存张数失败'));
    }
  };

  const handleChangeColor = async (mode: ColorMode) => {
    if (!chapterId) return;
    setColorModeState(mode);
    try {
      await setColorMode(chapterId, mode);
    } catch (err) {
      toast.error(errorMessage(err, '保存颜色模式失败'));
    }
  };

  // ── 漫画生成（SSE） ──
  const handleGenerateImages = async () => {
    if (!chapterId || scenes.length === 0) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setPhase('generating');
    setError(null);
    setImages([]);
    setProgress(null);
    try {
      for await (const ev of generateMangaStream(chapterId, controller.signal)) {
        // SSE 各事件共用的负载形状（progress/image/error 字段互斥）
        interface MangaEventPayload {
          current?: number;
          total?: number;
          prompt?: string | null;
          id?: number;
          image_number?: number;
          image_path?: string;
          error?: string;
        }
        let data: MangaEventPayload;
        try {
          data = JSON.parse(ev.data);
        } catch {
          continue;
        }
        switch (ev.event) {
          case 'progress': {
            if (typeof data.current !== 'number' || typeof data.total !== 'number') break;
            setProgress({ current: data.current, total: data.total, prompt: data.prompt ?? undefined });
            break;
          }
          case 'image': {
            if (
              typeof data.id !== 'number' ||
              typeof data.image_number !== 'number' ||
              typeof data.image_path !== 'string'
            ) {
              break;
            }
            const { id, image_number, image_path } = data;
            setImages((prev) => {
              const next = prev.filter((i) => i.image_number !== image_number);
              return [...next, {
                id,
                image_number,
                image_path,
                prompt: data.prompt ?? null,
              }].sort((a, b) => a.image_number - b.image_number);
            });
            break;
          }
          case 'done':
            toast.success('漫画生成完成');
            break;
          case 'error':
            setError(data.error ?? '生成失败');
            break;
        }
      }
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) setError(errorMessage(err, '生成中断'));
    } finally {
      abortRef.current = null;
      setProgress(null);
      setPhase('gallery');
    }
  };

  const handleAbort = () => {
    abortRef.current?.abort();
  };

  // ── 单张重绘 ──
  const startRegenerate = (img: MangaImage) => {
    setRegenerating(img.image_number);
    setRegenerateText(img.prompt ?? '');
  };

  const confirmRegenerate = async (imageNumber: number) => {
    if (!chapterId || !regenerateText.trim()) return;
    setRegenerating((n) => (n === imageNumber ? -2 : n));
    try {
      const res = await regenerateImage(chapterId, imageNumber, regenerateText.trim());
      setImages((prev) =>
        prev
          .map((i) =>
            i.image_number === res.image_number
              ? { ...i, image_path: res.image_path, prompt: res.prompt }
              : i,
          )
          .sort((a, b) => a.image_number - b.image_number),
      );
      toast.success(`第 ${imageNumber} 格已重绘`);
    } catch (err) {
      toast.error(errorMessage(err, '重绘失败'));
    } finally {
      setRegenerating(null);
    }
  };

  // ── 下载 ──
  const handleDownload = () => {
    images.forEach((img) => {
      const a = document.createElement('a');
      a.href = mangaImageUrl(img.image_path);
      a.download = `漫画_第${chapterId ?? 0}章_${String(img.image_number).padStart(2, '0')}.png`;
      a.click();
    });
  };

  // ── 灯箱键盘 ──
  useEffect(() => {
    if (lightboxIdx < 0) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setLightboxIdx(-1);
      if (e.key === 'ArrowLeft') setLightboxIdx((i) => (i > 0 ? i - 1 : i));
      if (e.key === 'ArrowRight') setLightboxIdx((i) => (i < images.length - 1 ? i + 1 : i));
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [lightboxIdx, images.length]);

  const generating = phase === 'generating';
  const hasImages = images.length > 0;
  const currentChapter = chapters.find((c) => c.id === chapterId) ?? null;

  return (
    <div className="lab-studio">
      {/* 顶栏 */}
      <div className="lab-studio-bar">
        <button className="lab-back" onClick={onBack}>
          ← 实验室
        </button>
        <div className="lab-studio-title">
          <span className="lab-studio-name">漫画工坊</span>
          <span className="lab-studio-note">角色外貌由故事记忆保持一致</span>
        </div>
        <div className="lab-studio-actions">
          {hasImages && (
            <button className="lab-btn" onClick={handleDownload}>
              <Download size={13} /> 下载
            </button>
          )}
          <StoryPicker stories={stories} value={storyId} onChange={setStoryId} placeholder="选一部作品" />
          <select
            className="lab-select"
            value={chapterId ?? ''}
            onChange={(e) => setChapterId(Number(e.target.value))}
            disabled={!storyId || chapters.length === 0}
          >
            <option value="" disabled>
              {chapters.length === 0 ? '暂无章节' : '选一章'}
            </option>
            {chapters.map((c) => (
              <option key={c.id} value={c.id}>
                第 {c.chapter_number} 章{c.title ? ` · ${c.title}` : ''}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* 工具栏 */}
      <div className="lab-toolbar">
        {!generating && phase === 'scenes' && (
          <>
            <button
              className="lab-btn lab-btn-primary"
              onClick={handleGenerateScenes}
              disabled={!chapterId}
            >
              <RefreshCw size={13} />
              {scenes.length > 0 ? '重新提取分镜' : '提取分镜'}
            </button>
            {scenes.length > 0 && (
              <>
                <div className="lab-tool-group">
                  <span className="lab-tool-label">颜色</span>
                  <button
                    className={`lab-btn ${colorMode === 'color' ? 'lab-btn-active' : ''}`}
                    onClick={() => handleChangeColor(colorMode === 'color' ? 'bw' : 'color')}
                  >
                    {colorMode === 'color' ? '彩色' : '黑白'}
                    <ChevronDown size={11} className="lab-btn-caret" />
                  </button>
                  {colorMode === 'bw' && (
                    <span className="lab-tool-hint" title="点击切换彩色">
                      点击可切换彩色
                    </span>
                  )}
                </div>
                <div className="lab-tool-group">
                  <span className="lab-tool-label">格数</span>
                  <select
                    className="lab-select"
                    value={imageCount}
                    onChange={(e) => handleChangeImageCount(Number(e.target.value))}
                    disabled={hasImages}
                  >
                    {ALLOWED_IMAGE_COUNTS.map((n) => (
                      <option key={n} value={n}>
                        {n} 格
                      </option>
                    ))}
                  </select>
                </div>
                <button className="lab-btn lab-btn-primary" onClick={handleGenerateImages}>
                  <ImageIcon size={13} />
                  {hasImages ? '继续生成' : '生成漫画'}
                </button>
              </>
            )}
          </>
        )}
        {generating && (
          <div className="lab-tool-group">
            <Loader2 size={13} className="lab-spin" />
            <span className="lab-tool-label">
              出图中 {progress ? `${progress.current}/${progress.total}` : ''}
            </span>
            <button className="lab-btn lab-btn-danger" onClick={handleAbort}>
              <Square size={11} /> 停止
            </button>
          </div>
        )}
      </div>

      {/* 错误横幅 */}
      {error && (
        <div className="lab-error">
          {error}
          <button onClick={() => setError(null)} title="关闭">
            <X size={12} />
          </button>
        </div>
      )}

      {/* 主体 */}
      <div className="lab-studio-body">
        {!chapterId && (
          <div className="lab-blank">
            <ImageIcon size={28} />
            <p>先选一部作品和一章，再提取分镜。</p>
            <p className="lab-blank-sub">分镜提取直接读取章节正文；还没有正文的章节请先去写作页写内容。</p>
          </div>
        )}

        {chapterId && phase === 'loading-scenes' && (
          <div className="lab-blank">
            <Loader2 size={22} className="lab-spin" />
            <p>加载章节分镜…</p>
          </div>
        )}

        {/* 分镜编辑 */}
        {chapterId && !generating && (phase === 'scenes' || phase === 'gen-scenes') && !hasImages && (
          <div className="lab-scenes">
            {phase === 'gen-scenes' && (
              <div className="lab-gen-scenes-hint">
                <Loader2 size={14} className="lab-spin" />
                AI 正在把{currentChapter ? `第 ${currentChapter.chapter_number} 章` : '本章'}拆成分镜…
              </div>
            )}
            {phase === 'scenes' && scenes.length === 0 && (
              <div className="lab-blank">
                <RefreshCw size={24} />
                <p>还没有分镜。点上方「提取分镜」，AI 会把这一章拆成 {imageCount} 个画面描述。</p>
              </div>
            )}
            {phase === 'scenes' && scenes.length > 0 && (
              <>
                <div className="lab-scenes-head">
                  <span className="lab-scenes-title">分镜脚本（可编辑）</span>
                  <button
                    className="lab-link"
                    onClick={() => saveAllScenes(scenes)}
                    disabled={savingScenes}
                  >
                    {savingScenes ? '保存中…' : '保存修改'}
                  </button>
                </div>
                <div className="lab-scenes-list">
                  {scenes.map((scene, idx) => (
                    <div key={idx} className="lab-scene-card">
                      <span className="lab-scene-no">{String(idx + 1).padStart(2, '0')}</span>
                      {editingIdx === idx ? (
                        <>
                          <textarea
                            className="lab-scene-input"
                            value={editText}
                            onChange={(e) => setEditText(e.target.value)}
                            rows={3}
                            autoFocus
                          />
                          <span className="lab-scene-actions">
                            <button className="lab-icon-btn lab-icon-ok" onClick={() => saveEdit(idx)} title="保存">
                              <Check size={14} />
                            </button>
                            <button className="lab-icon-btn" onClick={() => setEditingIdx(-1)} title="取消">
                              <X size={14} />
                            </button>
                          </span>
                        </>
                      ) : (
                        <>
                          <p className="lab-scene-text">{scene}</p>
                          <span className="lab-scene-actions">
                            <button className="lab-icon-btn" onClick={() => startEdit(idx)} title="编辑">
                              <Pencil size={13} />
                            </button>
                          </span>
                        </>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {/* 画廊 */}
        {hasImages && (
          <div className="lab-gallery">
            {generating && (
              <div className="lab-gen-scenes-hint">
                <Loader2 size={14} className="lab-spin" />
                正在出图 {progress ? `${progress.current}/${progress.total}` : ''}
                {progress?.prompt ? ` · ${progress.prompt.slice(0, 30)}…` : ''}
              </div>
            )}
            <div className="lab-gallery-grid">
              {Array.from({ length: Math.max(imageCount, images.length) }, (_, i) => {
                const n = i + 1;
                const img = images.find((x) => x.image_number === n);
                return (
                  <div key={n} className={`lab-cell ${img ? 'lab-cell-done' : ''}`}>
                    {img ? (
                      <button className="lab-cell-img" onClick={() => setLightboxIdx(images.findIndex((x) => x.id === img.id))}>
                        <img src={mangaImageUrl(img.image_path)} alt={`第 ${n} 格`} loading="lazy" />
                      </button>
                    ) : (
                      <div className="lab-cell-ph">
                        <span className="lab-cell-n">{String(n).padStart(2, '0')}</span>
                        {generating ? (
                          <Loader2 size={14} className="lab-spin" />
                        ) : (
                          <span className="lab-cell-t">待生成</span>
                        )}
                      </div>
                    )}
                    <div className="lab-cell-cap">
                      {regenerating === n ? (
                        <div className="lab-cell-regen">
                          <textarea
                            className="lab-scene-input"
                            value={regenerateText}
                            onChange={(e) => setRegenerateText(e.target.value)}
                            rows={3}
                            autoFocus
                          />
                          <div className="lab-cell-regen-actions">
                            <button className="lab-icon-btn lab-icon-ok" onClick={() => confirmRegenerate(n)} title="重绘">
                              <Check size={13} />
                            </button>
                            <button className="lab-icon-btn" onClick={() => setRegenerating(null)} title="取消">
                              <X size={13} />
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <p className="lab-cell-prompt" title={img?.prompt ?? ''}>
                            {img?.prompt ?? scenes[n - 1] ?? '—'}
                          </p>
                          {img && (
                            <button
                              className="lab-icon-btn"
                              onClick={() => startRegenerate(img)}
                              disabled={regenerating === -2}
                              title="改描述并重绘这一格"
                            >
                              {regenerating === -2 ? <Loader2 size={12} className="lab-spin" /> : <RefreshCw size={12} />}
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* 灯箱 */}
      {lightboxIdx >= 0 && images[lightboxIdx] && (
        <div className="lab-lightbox" onClick={() => setLightboxIdx(-1)}>
          <img
            src={mangaImageUrl(images[lightboxIdx].image_path)}
            alt={`第 ${images[lightboxIdx].image_number} 格`}
            onClick={(e) => e.stopPropagation()}
          />
          <div className="lab-lightbox-meta">
            <span>
              {images[lightboxIdx].image_number} / {images.length}
            </span>
            <span className="lab-lightbox-prompt">{images[lightboxIdx].prompt}</span>
          </div>
          <button
            className="lab-lightbox-nav lab-lightbox-prev"
            onClick={(e) => {
              e.stopPropagation();
              setLightboxIdx((i) => (i > 0 ? i - 1 : i));
            }}
          >
            ‹
          </button>
          <button
            className="lab-lightbox-nav lab-lightbox-next"
            onClick={(e) => {
              e.stopPropagation();
              setLightboxIdx((i) => (i < images.length - 1 ? i + 1 : i));
            }}
          >
            ›
          </button>
          <button className="lab-lightbox-close" onClick={() => setLightboxIdx(-1)}>
            <X size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
