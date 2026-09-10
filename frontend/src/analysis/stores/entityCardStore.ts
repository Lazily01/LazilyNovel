import { create } from "zustand"
import type { EntityType } from "@/api/types"

export interface EntityCardTarget {
  name: string
  type: EntityType
}

/**
 * 「当前要看谁的人物档案」的全局槽位。
 *
 * 各世界观页面（百科/关系图/地图/时间线/势力/故事线）通过 openCard 打开档案，
 * 由挂在页面上的 <EntityCardDrawer> 读 current 渲染 EntityModal。
 *
 * 历史包袱已清理：这里曾有 loading/profile/error/profileCache/reloadNonce，
 * 以及一个 10 层的 breadcrumbs 栈与 navigateTo/goBack，但它们零调用 ——
 * 档案数据现在由 EntityModal 自持，合并/拆分后的刷新走它注入的回调。
 */
interface EntityCardState {
  /** 当前要展示档案的实体；null 表示抽屉关闭。 */
  current: EntityCardTarget | null
  openCard: (name: string, type: EntityType) => void
  close: () => void
}

export const useEntityCardStore = create<EntityCardState>((set) => ({
  current: null,

  openCard: (name, type) => set({ current: { name, type } }),

  close: () => set({ current: null }),
}))
