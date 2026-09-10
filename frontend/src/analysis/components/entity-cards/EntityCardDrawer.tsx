/**
 * EntityCardDrawer（薄壳）· 统一为居中 EntityModal
 * 2026-09-10：保留 useEntityCardStore 接口（各页面 openCard 零改动），
 * 内部改为渲染居中弹窗 EntityModal——不再侧边滑出。
 * 概念词条不在此路径：EncyclopediaPage 走它自己的概念详情面板。
 */
import { useEntityCardStore } from "@/stores/entityCardStore"
import EntityModal from "@/components/person/EntityModal"

export function EntityCardDrawer({ novelId }: { novelId: string }) {
  const open = useEntityCardStore((s) => s.open)
  const breadcrumbs = useEntityCardStore((s) => s.breadcrumbs)
  const close = useEntityCardStore((s) => s.close)

  if (!open) return null

  const current = breadcrumbs[breadcrumbs.length - 1]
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
