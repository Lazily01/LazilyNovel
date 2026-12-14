/**
 * EntityCardDrawer（薄壳）· 各世界观页面共用的 Notion 式 Side Peek 侧抽屉挂载点
 * 统一承载人物 / 地点 / 物品 / 组织 / 概念（worldview concept）五类实体详查。
 */
import { useEntityCardStore } from "@/stores/entityCardStore"
import EntityModal from "@/components/person/EntityModal"

export function EntityCardDrawer({ novelId }: { novelId: string }) {
  const current = useEntityCardStore((s) => s.current)
  const close = useEntityCardStore((s) => s.close)

  if (!current) return null

  return (
    <EntityModal
      novelId={novelId}
      type={current.type}
      name={current.name}
      onClose={close}
    />
  )
}
