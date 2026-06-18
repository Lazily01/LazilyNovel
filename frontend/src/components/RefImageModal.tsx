/**
 * 漫画分镜的"垫图"管理 Modal。
 *
 * 数据模型：
 * - 一个章节的垫图来源有 3 种：none（未设置） / chapter（章节级覆盖） / story 或 asset_group（全局回落）
 * - 章节级是覆盖型：上传后只对当前章节生效；删完最后一张会自动回落到全局
 * - 上传/删除的实际 API 调用在父组件（MangaPanel）里完成，本组件只渲染并向上抛事件
 */
import { ImagePlus, Loader2, Trash2, X } from 'lucide-react';
import { mangaThumbUrl, type Chapter, type RefImage, type RefSource } from '../api';

interface Props {
  open: boolean;
  chapter: Chapter | null;
  refImages: RefImage[];
  refSource: RefSource;
  refMax: number;
  refUploading: boolean;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onClose: () => void;
  /** 父组件提供：删除当前章节垫图（会处理后续 fallback 加载） */
  onDeleteChapterRef: (filename: string) => Promise<void>;
}

export default function RefImageModal({
  open,
  chapter,
  refImages,
  refSource,
  refMax,
  refUploading,
  fileInputRef,
  onClose,
  onDeleteChapterRef,
}: Props) {
  if (!open) return null;

  const isGlobal = refSource === 'story' || refSource === 'asset_group';
  const reachedLimit = refImages.length >= refMax && refSource === 'chapter';
  const sourceHint =
    refSource === 'chapter'
      ? '本话自定义垫图（覆盖全局）'
      : isGlobal
        ? '当前显示全局垫图'
        : '尚未上传垫图';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#3b2416]/30 backdrop-blur-sm p-4 animate-pop-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl glass-strong rounded-3xl max-h-[85vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-white/40">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-xl bg-gradient-to-br from-emerald-300 to-teal-300 flex items-center justify-center shadow-sm">
              <ImagePlus size={13} className="text-white" />
            </div>
            <h3 className="text-sm font-bold text-slate-700">垫图管理</h3>
            <span className="text-xs text-slate-500 px-2 py-0.5 rounded-full bg-white/60">
              {refImages.length}/{refMax} 张
              {isGlobal && refImages.length > 0 && <span className="ml-2 text-blue-500">· 全局</span>}
            </span>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-full text-slate-400 hover:text-slate-700 hover:bg-white/60 transition"
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5">
          <p className="text-xs text-slate-500 mb-4 leading-relaxed">
            上传角色参考图，AI 生成漫画时会保持人物外貌一致性。
            {isGlobal && refImages.length > 0 && (
              <> 当前显示首页设置的全局垫图；上传新图将创建本话专属垫图覆盖全局。</>
            )}
          </p>
          {refImages.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-12 text-violet-400 text-sm gap-2 border-2 border-dashed border-violet-200 bg-white/30 rounded-3xl">
              <ImagePlus size={32} className="opacity-70" />
              <span className="font-medium">还没有垫图，点击下方按钮上传</span>
            </div>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
              {refImages.map((img) => (
                <div
                  key={img.filename}
                  className="relative group aspect-square rounded-2xl overflow-hidden border border-white/60 bg-white/40 shadow-sm"
                >
                  <img
                    src={mangaThumbUrl(img.image_path, 480, img.filename)!}
                    alt={img.filename}
                    className="w-full h-full object-cover"
                    loading="lazy"
                    decoding="async"
                  />
                  <div className="absolute inset-0 bg-black/0 group-hover:bg-black/30 transition-colors flex items-end justify-between p-2 pointer-events-none">
                    <span className="text-[10px] text-white bg-black/60 px-1.5 py-0.5 rounded-full">
                      {img.size_kb} KB
                    </span>
                  </div>
                  {refSource === 'chapter' && chapter && (
                    <button
                      onClick={() => onDeleteChapterRef(img.filename)}
                      className="absolute top-1.5 right-1.5 p-1.5 rounded-full bg-white/90 hover:bg-rose-500 text-rose-500 hover:text-white shadow-md transition"
                      title="删除"
                    >
                      <Trash2 size={11} />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="px-5 py-3 border-t border-white/40 bg-white/30 flex items-center justify-between gap-2">
          <span className="text-xs text-slate-500">{sourceHint}</span>
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={!chapter || refUploading || reachedLimit}
            className="flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-full
                       bg-gradient-to-r from-violet-400 to-pink-400 hover:from-violet-500 hover:to-pink-500 text-white
                       disabled:opacity-30 disabled:cursor-not-allowed transition shadow-md hover:scale-105"
            title={reachedLimit ? `已达上限 ${refMax} 张` : '上传一张垫图'}
          >
            {refUploading ? <Loader2 size={13} className="animate-spin" /> : <ImagePlus size={13} />}
            {isGlobal && refImages.length > 0 ? '上传本话垫图' : '添加垫图'}
          </button>
        </div>
      </div>
    </div>
  );
}
