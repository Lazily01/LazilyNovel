/**
 * 漫画图片放大查看器（Lightbox）
 * - 全屏遮罩 + 居中图片 + 上/下/关闭按钮
 * - 上下键 / 滚轮 / 箭头键导航交由父组件处理（绑在 ref 上的事件）
 * - 关闭由父组件控制 selectedIndex 完成
 */
import { forwardRef } from 'react';
import { ChevronDown, ChevronUp, X } from 'lucide-react';

interface LightboxImage {
  image_number: number;
  image_path: string;
}

interface Props {
  image: LightboxImage;
  imageUrl: string;
  index: number;
  total: number;
  imageCount: number;
  onClose: () => void;
  onNavigate: (dir: 'prev' | 'next') => void;
}

const MangaLightbox = forwardRef<HTMLDivElement, Props>(function MangaLightbox(
  { image, imageUrl, index, total, imageCount, onClose, onNavigate },
  ref,
) {
  const stopAndCall = (fn: () => void) => (e: React.MouseEvent) => {
    e.stopPropagation();
    fn();
  };

  return (
    <div
      ref={ref}
      className="fixed inset-0 z-50 flex flex-col items-center justify-center cursor-pointer select-none animate-pop-in"
      style={{
        background:
          'radial-gradient(circle at 50% 50%, rgba(139, 94, 60, 0.42), rgba(33, 23, 16, 0.94))',
        backdropFilter: 'blur(8px)',
      }}
      onClick={onClose}
    >
      <button
        className="absolute top-4 right-4 p-2.5 rounded-full bg-white/20 hover:bg-white/40 backdrop-blur text-white transition z-10 hover:scale-110"
        onClick={stopAndCall(onClose)}
      >
        <X size={22} />
      </button>
      <div className="absolute top-4 left-4 px-3.5 py-1.5 bg-white/20 backdrop-blur rounded-full text-sm text-white font-mono shadow-lg">
        {image.image_number} / {imageCount}
      </div>
      {index > 0 && (
        <button
          className="absolute top-16 left-1/2 -translate-x-1/2 p-2.5 rounded-full bg-white/20 hover:bg-white/40 backdrop-blur text-white transition z-10 hover:scale-110"
          onClick={stopAndCall(() => onNavigate('prev'))}
        >
          <ChevronUp size={20} />
        </button>
      )}
      <img
        src={imageUrl}
        alt={`Panel ${image.image_number}`}
        className="max-w-[90%] max-h-[75vh] object-contain rounded-[1.4rem] shadow-2xl shadow-black/50"
        onClick={(e) => e.stopPropagation()}
      />
      {index < total - 1 && (
        <button
          className="absolute bottom-16 left-1/2 -translate-x-1/2 p-2.5 rounded-full bg-white/20 hover:bg-white/40 backdrop-blur text-white transition z-10 hover:scale-110"
          onClick={stopAndCall(() => onNavigate('next'))}
        >
          <ChevronDown size={20} />
        </button>
      )}
    </div>
  );
});

export default MangaLightbox;
