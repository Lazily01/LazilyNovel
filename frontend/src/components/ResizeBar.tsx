import { PanelResizeHandle } from 'react-resizable-panels';

/**
 * 拖拽分隔条：视觉是细灰线，命中区域 8px 方便鼠标 grab。
 * hover 翠绿，拖拽中亮翠绿。
 */
export default function ResizeBar() {
  return (
    <PanelResizeHandle className="group relative w-2 flex items-center justify-center cursor-col-resize select-none">
      <div className="w-px h-12 bg-stone-200 group-hover:bg-emerald-400 group-data-[resize-handle-state=drag]:bg-emerald-500 transition-colors" />
    </PanelResizeHandle>
  );
}
