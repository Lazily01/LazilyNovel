/**
 * 漫画工坊面板。分镜编辑 + 漫画生成 + 画廊。
 *
 * 关注点分离：
 * - useMangaGeneration — 分镜/生成/重新生成/进度
 * - useChapterAssets — 角色设定/垫图/设定组
 * - genStore — 跨章节生成状态共享
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  ChevronDown, Download, ImageIcon, Loader2, Sparkles, Pencil, RefreshCw,
  Check, X, ImagePlus, Square,
} from 'lucide-react';
import {
  getColorMode, setColorMode,
  getImageCount, setImageCount,
  ALLOWED_IMAGE_COUNTS,
  mangaImageUrl, mangaThumbUrl,
  IMAGE_QUALITY_OPTIONS,
  IMAGE_QUALITY_CHANGE_EVENT,
  getImageQuality, setImageQuality,
  type Chapter,
  type ColorMode,
  type ImageQuality,
} from '../api';
import { genStore } from '../genStore';
import { useMangaGeneration } from '../hooks/useMangaGeneration';
import { useChapterAssets } from '../hooks/useChapterAssets';
import MangaLightbox from './MangaLightbox';
import RefImageModal from './RefImageModal';
import { MangaErrorBanner, MangaProgressBar } from './MangaProgressBar';
import CharacterProfileCard from './CharacterProfileCard';

interface Props {
  chapter: Chapter | null;
  onChapterRefresh?: (chapterId: number) => void;
}

const DEFAULT_IMAGE_COUNT = 10;

export default function MangaPanel({ chapter, onChapterRefresh }: Props) {
  // ── 生成流程 hook ──
  const gen = useMangaGeneration(chapter, onChapterRefresh);

  // ── 章节资源 hook ──
  const assets = useChapterAssets(chapter);

  // ── 独立状态：颜色/张数/画质（不依赖章节内容加载） ──
  const [colorMode, setColorModeState] = useState<ColorMode>('bw');
  const [imageCount, setImageCountState] = useState(DEFAULT_IMAGE_COUNT);
  const [showColorMenu, setShowColorMenu] = useState(false);
  const colorMenuRef = useRef<HTMLDivElement>(null);
  const [showQualityMenu, setShowQualityMenu] = useState(false);
  const qualityMenuRef = useRef<HTMLDivElement>(null);
  const [imageQuality, setImageQualityState] = useState<ImageQuality>(() => getImageQuality());
  const refFileRef = useRef<HTMLInputElement>(null);
  const lightboxRef = useRef<HTMLDivElement>(null);
  const [refModalOpen, setRefModalOpen] = useState(false);

  // 画质全局事件监听
  useEffect(() => {
    const onChange = () => setImageQualityState(getImageQuality());
    window.addEventListener(IMAGE_QUALITY_CHANGE_EVENT, onChange);
    return () => window.removeEventListener(IMAGE_QUALITY_CHANGE_EVENT, onChange);
  }, []);

  // 画质下拉 click-outside
  useEffect(() => {
    if (!showQualityMenu) return;
    const onClick = (e: MouseEvent) => {
      if (qualityMenuRef.current && !qualityMenuRef.current.contains(e.target as Node))
        setShowQualityMenu(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [showQualityMenu]);

  // 颜色下拉 click-outside
  useEffect(() => {
    if (!showColorMenu) return;
    const handler = (e: MouseEvent) => {
      if (colorMenuRef.current && !colorMenuRef.current.contains(e.target as Node))
        setShowColorMenu(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [showColorMenu]);

  // 章节切换时加载设置
  const chapterLoadRequestRef = useRef(0);
  useEffect(() => {
    const requestId = ++chapterLoadRequestRef.current;
    setColorModeState('bw');
    setImageCountState(DEFAULT_IMAGE_COUNT);
    setShowColorMenu(false);
    if (chapter) {
      getColorMode(chapter.id).then((m) => {
        if (chapterLoadRequestRef.current === requestId) setColorModeState(m);
      }).catch(() => {});
      getImageCount(chapter.id).then((c) => {
        if (chapterLoadRequestRef.current === requestId) setImageCountState(c);
      }).catch(() => {});
    }
  }, [chapter?.id]);

  const handleSelectColorMode = async (mode: ColorMode) => {
    if (!chapter) return;
    setShowColorMenu(false);
    await setColorMode(chapter.id, mode);
    setColorModeState(mode);
  };

  const handleSelectQuality = (q: ImageQuality) => {
    setImageQuality(q);
    setImageQualityState(q);
    setShowQualityMenu(false);
  };

  const generating = gen.isLiveGenerating || gen.phase === 'generating-images';
  const canChangeImageCount = !generating && gen.scenes.length === 0 && !gen.hasImages;

  // 灯箱导航
  const handleLightboxNav = useCallback((dir: 'prev' | 'next') => {
    gen.setLightboxIdx((cur) => {
      if (dir === 'prev' && cur > 0) return cur - 1;
      if (dir === 'next' && cur < gen.displayImages.length - 1) return cur + 1;
      return cur;
    });
  }, [gen.displayImages.length]);

  useEffect(() => {
    if (gen.lightboxIdx < 0) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') { e.preventDefault(); handleLightboxNav('prev'); }
      if (e.key === 'ArrowDown' || e.key === 'ArrowRight') { e.preventDefault(); handleLightboxNav('next'); }
      if (e.key === 'Escape') gen.setLightboxIdx(-1);
    };
    const wheelHandler = (e: WheelEvent) => {
      e.preventDefault();
      e.deltaY < 0 ? handleLightboxNav('prev') : handleLightboxNav('next');
    };
    window.addEventListener('keydown', handler);
    const lb = lightboxRef.current;
    lb?.addEventListener('wheel', wheelHandler, { passive: false });
    return () => {
      window.removeEventListener('keydown', handler);
      lb?.removeEventListener('wheel', wheelHandler);
    };
  }, [gen.lightboxIdx, handleLightboxNav]);

  // 停顿检测计时器
  const [, setNowTick] = useState(0);
  useEffect(() => {
    if (!generating) return;
    const id = window.setInterval(() => setNowTick((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, [generating]);

  const stallSeconds = gen.isLiveGenerating && genStore.get(chapter?.id ?? 0)
    ? Math.max(0, Math.floor((Date.now() - genStore.get(chapter!.id)!.lastEventAt) / 1000))
    : 0;
  const isStalled = gen.isLiveGenerating && stallSeconds >= 30;

  // ── JSX 开始 ──
  return (
    <div className="flex flex-col h-full">
      {/* 工具栏 */}
      <div className="relative z-50 h-12 px-3 md:px-5 border-b border-stone-200 bg-white flex items-center gap-1.5 md:gap-2 overflow-x-auto overflow-y-visible shrink-0">
        {/* 设定组选择 */}
        {assets.assetGroups.length > 0 && (
          <select
            value={assets.selectedAssetGroupId ?? ''}
            onChange={(e) => assets.selectAssetGroup(e.target.value)}
            disabled={!chapter || generating || assets.assetGroupSaving}
            className="max-w-[160px] px-3 py-1.5 text-xs font-medium rounded-lg bg-white text-stone-700 border border-stone-200 outline-none focus:ring-2 focus:ring-emerald-500/20 transition disabled:opacity-50 cursor-pointer"
            title="选择本话继承的全局角色卡和垫图组"
          >
            {assets.assetGroups.map((group) => (
              <option key={group.id ?? 'default'} value={group.id ?? ''}>
                {group.is_default ? '默认组' : group.name}
              </option>
            ))}
          </select>
        )}

        {/* 垫图 */}
        <div className="flex items-center gap-1">
          <input
            ref={refFileRef}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file || !chapter) return;
              assets.setRefUploading(true);
              try {
                const b64 = await new Promise<string>((resolve) => {
                  const reader = new FileReader();
                  reader.onload = () => resolve((reader.result as string).split(',')[1]);
                  reader.readAsDataURL(file);
                });
                await assets.uploadRef(b64);
              } catch (err: any) {
                gen.setErrorMsg(`上传垫图失败: ${err.message}`);
              } finally {
                assets.setRefUploading(false);
                e.target.value = '';
              }
            }}
          />
          <button
            onClick={() => setRefModalOpen(true)}
            disabled={!chapter}
            className={`shrink-0 flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              assets.refImages.length > 0
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100'
                : 'border border-stone-200 bg-white text-stone-600 hover:bg-stone-50'
            } disabled:opacity-40`}
            title={assets.refImages.length > 0 ? `已设置 ${assets.refImages.length} 张垫图·点击查看/管理` : '点击上传垫图参考'}
          >
            <ImagePlus size={13} />
            {assets.refImages.length > 0 ? `已垫图 ${assets.refImages.length}` : '垫图'}
          </button>
        </div>

        {/* 张数选择 */}
        {!generating && (gen.phase === 'idle' || gen.phase === 'editing-scenes') && (
          <select
            value={imageCount}
            onChange={async (e) => {
              const count = Number(e.target.value);
              const previous = imageCount;
              setImageCountState(count);
              if (chapter) {
                try { await setImageCount(chapter.id, count); }
                catch (err: any) { setImageCountState(previous); gen.setErrorMsg(`保存生成张数失败: ${err.message}`); }
              }
            }}
            disabled={!canChangeImageCount}
            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-white text-stone-700 border border-stone-200 outline-none focus:ring-2 focus:ring-emerald-500/20 transition disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            {ALLOWED_IMAGE_COUNTS.map((n) => <option key={n} value={n}>{n}张</option>)}
          </select>
        )}

        {/* 下载 */}
        {gen.hasImages && (
          <button
            onClick={() => {
              gen.displayImages.forEach((img) => {
                const a = document.createElement('a');
                a.href = mangaImageUrl(img.image_path);
                a.download = `panel_${img.image_number.toString().padStart(2, '0')}.png`;
                a.click();
              });
            }}
            className="shrink-0 flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg border border-stone-200 bg-white text-stone-600 hover:bg-stone-50 transition"
          >
            <Download size={13} />下载
          </button>
        )}

        {/* 生成分镜按钮 */}
        {!generating && (gen.phase === 'idle' || gen.phase === 'editing-scenes') && (
          <button
            onClick={gen.handleGenerateScenes}
            disabled={!chapter || !chapter?.messages?.length}
            className="shrink-0 flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-emerald-500 text-white disabled:opacity-40 disabled:cursor-not-allowed transition hover:bg-emerald-600"
          >
            <RefreshCw size={13} />
            {gen.scenes.length > 0 ? '重新生成分镜' : '生成分镜'}
          </button>
        )}

        {/* 分镜已有 → 颜色/画质/生成按钮 */}
        {!generating && gen.phase === 'editing-scenes' && gen.scenes.length > 0 && (
          <>
            {/* 颜色模式 */}
            <div className="relative z-[100]" ref={colorMenuRef}>
              <button
                onClick={() => setShowColorMenu((v) => !v)}
                className={`shrink-0 flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg transition ${
                  colorMode === 'color'
                    ? 'bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100'
                    : 'border border-stone-200 bg-white text-stone-600 hover:bg-stone-50'
                }`}
              >
                {colorMode === 'color'
                  ? <span className="w-3 h-3 rounded-full bg-gradient-to-br from-pink-400 via-violet-400 to-blue-400 shrink-0" />
                  : <span className="w-3 h-3 rounded-full bg-gradient-to-br from-white to-slate-400 border border-slate-300 shrink-0" />
                }
                {colorMode === 'color' ? '彩色' : '黑白'}
                <ChevronDown size={11} className={`transition-transform ${showColorMenu ? 'rotate-180' : ''}`} />
              </button>
              {showColorMenu && (
                <div className="absolute right-0 top-full mt-2 w-44 rounded-xl bg-white border border-stone-200 z-[999] overflow-hidden animate-pop-in shadow-xl">
                  {(['bw', 'color'] as ColorMode[]).map((mode) => (
                    <button
                      key={mode}
                      onClick={() => handleSelectColorMode(mode)}
                      className={`w-full flex items-center gap-2 px-3 py-2.5 text-xs transition hover:bg-white/60 ${
                        colorMode === mode ? 'text-emerald-700 font-bold bg-emerald-50' : 'text-stone-600'
                      }`}
                    >
                      <span className={`w-4 h-4 rounded-full border-2 border-slate-300 shrink-0 ${
                        mode === 'color'
                          ? 'bg-gradient-to-br from-pink-400 via-violet-400 to-blue-400'
                          : 'bg-gradient-to-br from-white to-slate-400'
                      }`} />
                      {mode === 'color' ? '彩色漫画' : '黑白漫画'}
                      {colorMode === mode && <Check size={12} className="ml-auto text-emerald-600" />}
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* 画质 */}
            <div className="relative z-[100]" ref={qualityMenuRef}>
              <button
                onClick={() => setShowQualityMenu((v) => !v)}
                className="shrink-0 flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-stone-200 bg-white text-stone-600 hover:bg-stone-50 transition"
              >
                <Sparkles size={11} className="text-emerald-500" />
                {IMAGE_QUALITY_OPTIONS.find((o) => o.value === imageQuality)?.label ?? '标准'}
                <ChevronDown size={11} className={`transition-transform ${showQualityMenu ? 'rotate-180' : ''}`} />
              </button>
              {showQualityMenu && (
                <div className="absolute right-0 top-full mt-2 w-56 rounded-xl bg-white border border-stone-200 z-[999] overflow-hidden animate-pop-in shadow-xl">
                  {IMAGE_QUALITY_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      onClick={() => handleSelectQuality(opt.value)}
                      className={`w-full flex flex-col items-start gap-0.5 px-3 py-2.5 text-left transition hover:bg-white/60 ${
                        imageQuality === opt.value ? 'bg-emerald-50' : ''
                      }`}
                    >
                      <span className={`flex items-center gap-2 text-xs ${
                        imageQuality === opt.value ? 'text-emerald-700 font-bold' : 'text-stone-600'
                      }`}>
                        {opt.label}
                        {imageQuality === opt.value && <Check size={11} className="ml-auto text-emerald-600" />}
                      </span>
                      <span className="text-[10px] text-stone-400">{opt.desc}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* 生成漫画按钮 */}
            <button
              onClick={() => gen.handleGenerateImages(imageCount)}
              className="shrink-0 flex items-center gap-1.5 px-4 py-1.5 text-xs font-bold rounded-lg bg-emerald-500 text-white transition hover:bg-emerald-600"
            >
              <Sparkles size={13} />
              {chapter && chapter.images.length > 0 && chapter.images.length < imageCount ? '继续生成漫画' : '生成漫画'}
            </button>
          </>
        )}

        {/* 生成分镜中 */}
        {gen.phase === 'generating-scenes' && (
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1.5 text-xs text-slate-500 px-2.5 py-1 rounded-full bg-white/60">
              <Loader2 size={13} className="animate-spin text-violet-500" />AI 生成分镜中…
            </span>
            <button
              onClick={gen.handleAbortScenes}
              className="flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-full bg-rose-100 hover:bg-rose-200 text-rose-500 border border-rose-200 transition"
            >
              <Square size={11} />停止
            </button>
          </div>
        )}
      </div>

      {/* 进度条 */}
      <MangaProgressBar
        visible={generating}
        statusMsg={gen.liveStatusMsg}
        current={gen.liveProgress.current}
        total={gen.liveProgress.total}
        stalled={isStalled}
        stallSeconds={stallSeconds}
        onAbort={gen.handleAbortManga}
      />

      {/* 错误横幅 */}
      <MangaErrorBanner message={gen.liveErrorMsg} />

      {/* 主体内容 */}
      <div className="relative z-0 flex-1 overflow-y-auto px-3 md:px-5 py-4 bg-stone-50">
        {/* 角色卡片 */}
        {(gen.phase === 'idle' || gen.phase === 'editing-scenes') && (
          <CharacterProfileCard
            text={assets.charText}
            source={assets.charSource}
            expanded={assets.charExpanded}
            editing={assets.charEditing}
            draft={assets.charDraft}
            saving={assets.charSaving}
            onToggleExpanded={() => assets.setCharExpanded(!assets.charExpanded)}
            onStartEdit={assets.startCharEdit}
            onCancelEdit={assets.cancelCharEdit}
            onDraftChange={assets.setCharDraft}
            onSave={assets.saveCharDraft}
            onResetToGlobal={assets.resetCharToGlobal}
          />
        )}

        {/* 分镜编辑器（无图时） */}
        {gen.scenes.length > 0 && gen.displayImages.length === 0 && !generating && (
          <div className="mb-6">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-xs font-bold text-[#7a4f2f] flex items-center gap-1.5">
                <span className="text-base">🎬</span>分镜脚本（可编辑）
              </h3>
              <button
                onClick={gen.handleSaveAllScenes}
                disabled={gen.savingScenes}
                className="text-xs text-violet-500 hover:text-violet-700 transition"
              >
                {gen.savingScenes ? '保存中…' : '保存修改'}
              </button>
            </div>
            <div className="space-y-2">
              {gen.scenes.map((scene, idx) => (
                <div key={idx} className="rounded-2xl manuscript-card overflow-hidden">
                  <div className="flex items-start gap-2 p-3">
                    <span className="shrink-0 w-7 h-7 flex items-center justify-center rounded-full bookmark-button text-[11px] font-bold mt-0.5">
                      {idx + 1}
                    </span>
                    {gen.editingIdx === idx ? (
                      <textarea
                        value={gen.editText}
                        onChange={(e) => gen.setEditText(e.target.value)}
                        className="flex-1 bg-[#fffdf7]/80 text-sm text-[#4f3a2a] rounded-2xl p-2.5 resize-none outline-none border border-amber-900/10 focus:border-amber-700/30 focus:ring-2 focus:ring-amber-700/15 transition"
                        rows={4}
                        autoFocus
                      />
                    ) : (
                      <div className="flex-1 min-w-0">
                        <p className={`text-xs text-[#6f513b] leading-relaxed ${gen.expandedScenes.has(idx) ? '' : 'line-clamp-2'}`}>
                          {scene}
                        </p>
                        <button
                          type="button"
                          onClick={() => gen.toggleSceneExpanded(idx)}
                          className="mt-1 text-xs text-violet-500 hover:text-violet-700 transition"
                        >
                          {gen.expandedScenes.has(idx) ? '收起' : '展开'}
                        </button>
                      </div>
                    )}
                    <div className="shrink-0 flex gap-1">
                      {gen.editingIdx === idx ? (
                        <>
                          <button onClick={() => gen.handleSceneSave(idx)} className="p-1.5 rounded-full hover:bg-emerald-100 text-emerald-500 transition"><Check size={14} /></button>
                          <button onClick={() => gen.setEditingIdx(-1)} className="p-1.5 rounded-full hover:bg-white/60 text-slate-400 transition"><X size={14} /></button>
                        </>
                      ) : (
                        <button onClick={() => gen.handleSceneEdit(idx)} className="p-1.5 rounded-full hover:bg-white/60 text-slate-400 hover:text-violet-600 transition"><Pencil size={12} /></button>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* 空状态 */}
        {gen.displayImages.length === 0 && !generating && gen.scenes.length === 0 && (
          <div className="flex flex-col items-center justify-center h-full text-[#8a7059] gap-3">
            <div className="w-16 h-16 rounded-[1.35rem] manuscript-card flex items-center justify-center animate-float-y">
              <ImageIcon size={26} strokeWidth={1.5} className="text-[#8b5e3c]" />
            </div>
            <span className="text-sm">生成分镜后，插画会像原稿一样铺在这里</span>
          </div>
        )}

        {/* 图片画廊 */}
        <div className="space-y-6">
          {gen.gallerySlots.map(({ image_number, scene, img }) => {
            const sceneIdx = image_number - 1;
            const isRegenerating = gen.regenIdx === image_number;
            return (
              <div key={image_number} className="group">
                {img ? (
                  <div
                    className="relative rounded-[1.4rem] overflow-hidden manuscript-card cursor-pointer hover:shadow-xl hover:shadow-amber-900/15 hover:scale-[1.01] transition-all duration-300"
                    onClick={() => {
                      const idx = gen.imageIndexByNumber.get(image_number);
                      if (idx !== undefined) gen.setLightboxIdx(idx);
                    }}
                  >
                    <img
                      src={mangaThumbUrl(img.image_path, 1280, isRegenerating ? Date.now() : undefined)!}
                      alt={`Panel ${image_number}`}
                      className={`w-full object-contain ${isRegenerating ? 'opacity-30' : ''}`}
                      loading="lazy"
                    />
                    <div className="absolute top-3 left-3 px-2.5 py-1 bg-[#fff8ea]/90 backdrop-blur rounded-full text-[10px] text-[#7a4f2f] font-bold shadow-sm">
                      {image_number}/{imageCount}
                    </div>
                    {scenes[image_number - 1] && !isRegenerating && !generating && (
                      <button
                        onClick={(e) => { e.stopPropagation(); gen.handleRegenImage(image_number, imageCount); }}
                        className="absolute top-3 right-3 p-2 rounded-full bg-[#fff8ea]/90 backdrop-blur hover:bg-[#8b5e3c] text-[#8b5e3c] hover:text-white transition shadow-md hover:scale-110"
                        title="重新生成此图"
                      >
                        <RefreshCw size={12} />
                      </button>
                    )}
                    {isRegenerating && (
                      <div className="absolute inset-0 flex items-center justify-center">
                        <div className="flex flex-col items-center gap-2">
                          <Loader2 size={32} className="animate-spin text-[#8b5e3c]" />
                          <span className="text-sm text-[#6f513b] font-medium">重新绘制中…</span>
                        </div>
                      </div>
                    )}
                    <div className="absolute inset-0 bg-black/0 group-hover:bg-black/15 transition-colors flex items-center justify-center opacity-0 group-hover:opacity-100">
                      <span className="bg-[#fff8ea]/95 backdrop-blur text-[#7a4f2f] text-xs font-semibold px-3 py-1.5 rounded-full shadow-md">查看原稿</span>
                    </div>
                  </div>
                ) : (
                  <div className="relative rounded-[1.4rem] overflow-hidden border-2 border-dashed border-amber-900/20 bg-[#fff8ea]/35 backdrop-blur h-64 flex items-center justify-center">
                    <div className="absolute top-3 left-3 px-2.5 py-1 bg-white/80 backdrop-blur rounded-full text-[10px] text-slate-500 font-bold">
                      {image_number}/{imageCount}
                    </div>
                    <div className="flex flex-col items-center gap-2 text-violet-300">
                      {generating ? <Loader2 size={24} className="animate-spin" /> : <ImageIcon size={28} strokeWidth={1.5} />}
                      <span className="text-xs font-medium">{generating ? '等待生成…' : '未生成'}</span>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* 灯箱 */}
      {gen.lightboxImg && gen.lightboxIdx >= 0 && (
        <MangaLightbox
          ref={lightboxRef}
          imagePath={gen.lightboxImg.image_path}
          prompt={gen.lightboxImg.prompt}
          imageNumber={gen.lightboxImg.image_number}
          onClose={() => gen.setLightboxIdx(-1)}
          onPrev={() => handleLightboxNav('prev')}
          onNext={() => handleLightboxNav('next')}
          hasPrev={gen.lightboxIdx > 0}
          hasNext={gen.lightboxIdx < gen.displayImages.length - 1}
        />
      )}

      {/* 垫图弹窗 */}
      {chapter && (
        <RefImageModal
          open={refModalOpen}
          chapter={chapter}
          refImages={assets.refImages}
          refSource={assets.refSource}
          refMax={assets.refMax}
          refUploading={assets.refUploading}
          fileInputRef={refFileRef}
          onClose={() => setRefModalOpen(false)}
          onDeleteChapterRef={assets.removeRef}
        />
      )}
    </div>
  );
}
