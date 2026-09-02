/**
 * 标签避让布局：AABB 碰撞检测 + 8 候选锚点贪心放置。
 * 输入屏幕空间的图标位置与标签尺寸，输出每个标签的锚点/偏移/文字对齐。
 */

export interface LabelRect {
  x: number; y: number; w: number; h: number
  name: string; priority: number
  iconScreenX: number; iconScreenY: number
  labelW: number; labelH: number
  iconSize: number; fontSize: number
}

export interface LabelPlacement {
  anchor: string
  offsetX: number   // screen-space dx from icon center
  offsetY: number   // screen-space dy from icon center
  textAnchor: string // "middle" | "start" | "end"
}

const ANCHOR_CANDIDATES: {
  name: string
  textAnchor: string
  getOffset: (iconH: number, fh: number) => { dx: number; dy: number }
}[] = [
  { name: "bottom",       textAnchor: "middle", getOffset: (iconH, fh) => ({ dx: 0, dy: iconH / 2 + fh * 0.9 }) },
  { name: "right",        textAnchor: "start",  getOffset: (iconH) => ({ dx: iconH / 2 + 4, dy: 0 }) },
  { name: "top-right",    textAnchor: "start",  getOffset: (iconH, fh) => ({ dx: iconH / 2 + 2, dy: -(fh * 0.5 + 2) }) },
  { name: "top",          textAnchor: "middle", getOffset: (iconH, fh) => ({ dx: 0, dy: -(iconH / 2 + fh * 0.3 + 4) }) },
  { name: "top-left",     textAnchor: "end",    getOffset: (iconH, fh) => ({ dx: -(iconH / 2 + 2), dy: -(fh * 0.5 + 2) }) },
  { name: "left",         textAnchor: "end",    getOffset: (iconH) => ({ dx: -(iconH / 2 + 4), dy: 0 }) },
  { name: "bottom-left",  textAnchor: "end",    getOffset: (iconH, fh) => ({ dx: -(iconH / 2 + 2), dy: fh * 0.5 + 2 }) },
  { name: "bottom-right", textAnchor: "start",  getOffset: (iconH, fh) => ({ dx: iconH / 2 + 2, dy: fh * 0.5 + 2 }) },
]

/** 计算某锚点偏移下标签的屏幕空间 AABB。 */
function computeAnchorRect(
  iconSX: number, iconSY: number,
  dx: number, dy: number,
  labelW: number, labelH: number,
  textAnchor: string,
): { x: number; y: number; w: number; h: number } {
  const cx = iconSX + dx
  const cy = iconSY + dy
  let x: number
  if (textAnchor === "middle") {
    x = cx - labelW / 2
  } else if (textAnchor === "start") {
    x = cx
  } else {
    // "end"
    x = cx - labelW
  }
  return { x, y: cy - labelH / 2, w: labelW, h: labelH }
}

/** 贪心避让：按优先级排序，逐个尝试 8 个锚点，全部碰撞则隐藏该标签。 */
export function computeLabelLayout(rects: LabelRect[]): Map<string, LabelPlacement> {
  const sorted = [...rects].sort((a, b) => b.priority - a.priority)
  const result = new Map<string, LabelPlacement>()

  const cellSize = 60
  const grid = new Map<number, { x: number; y: number; w: number; h: number }[]>()

  const cellKeyAt = (cx: number, cy: number) => cx * 100003 + cy

  const getCellRange = (r: { x: number; y: number; w: number; h: number }) => ({
    x0: Math.floor(r.x / cellSize),
    x1: Math.floor((r.x + r.w) / cellSize),
    y0: Math.floor(r.y / cellSize),
    y1: Math.floor((r.y + r.h) / cellSize),
  })

  const checkCollision = (rect: { x: number; y: number; w: number; h: number }): boolean => {
    const { x0, x1, y0, y1 } = getCellRange(rect)
    for (let cx = x0; cx <= x1; cx++) {
      for (let cy = y0; cy <= y1; cy++) {
        const cell = grid.get(cellKeyAt(cx, cy))
        if (!cell) continue
        for (const p of cell) {
          if (
            rect.x < p.x + p.w && rect.x + rect.w > p.x &&
            rect.y < p.y + p.h && rect.y + rect.h > p.y
          ) return true
        }
      }
    }
    return false
  }

  const registerRect = (rect: { x: number; y: number; w: number; h: number }) => {
    const { x0, x1, y0, y1 } = getCellRange(rect)
    for (let cx = x0; cx <= x1; cx++) {
      for (let cy = y0; cy <= y1; cy++) {
        const key = cellKeyAt(cx, cy)
        let cell = grid.get(key)
        if (!cell) { cell = []; grid.set(key, cell) }
        cell.push(rect)
      }
    }
  }

  for (const r of sorted) {
    let placed = false
    for (const anchor of ANCHOR_CANDIDATES) {
      const { dx, dy } = anchor.getOffset(r.iconSize, r.fontSize)
      const rect = computeAnchorRect(
        r.iconScreenX, r.iconScreenY,
        dx, dy,
        r.labelW, r.labelH,
        anchor.textAnchor,
      )
      if (!checkCollision(rect)) {
        registerRect(rect)
        result.set(r.name, {
          anchor: anchor.name,
          offsetX: dx,
          offsetY: dy,
          textAnchor: anchor.textAnchor,
        })
        placed = true
        break
      }
    }
    if (!placed) {
      // 8 个锚点全部碰撞——标签保持隐藏
    }
  }
  return result
}
