/**
 * EntityCardDrawer（薄壳）· 各世界观页面共用的档案挂载点
 *
 * 2026-09-10：保留 useEntityCardStore 的 openCard 接口（各页面零改动），
 * 内部改为渲染居中弹窗 EntityModal——不再侧边滑出。
 * 概念词条不在此路径：EncyclopediaPage 走它自己的概念详情面板。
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
      type={current.type as "person" | "location" | "item" | "org"}
      name={current.name}
      onClose={close}
    />
  )
}
