/**
 * 多边形顶点的共享类型。
 *
 * 历史上这里还有一套「手绘抖动」的边扰动实现（distortPolygonEdges 及其
 * hashNoise / smoothNoise），零引用已删除 —— 后端 map_layout_service.py
 * 仍在实现该效果，前端不再重复一份。
 *
 * 文件名保留是因为 `Point` 被 56 处引用；改名会牵动无关文件。
 */

export type Point = [number, number]
