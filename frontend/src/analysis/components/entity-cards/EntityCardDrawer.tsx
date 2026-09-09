/**
 * EntityCardDrawer（薄壳）· 统一为居中 EntityModal
 * 2026-09-10：保留 useEntityCardStore 接口（各页面 openCard 零改动），
 * 内部改为渲染居中弹窗 EntityModal——不再侧边滑出。
 * 结构类(concept)继续用旧版概念弹窗（数据源为百科中的概念词条）。
 */
import { useEntityCardStore } from "@/stores/entityCardStore"
import EntityModal from "@/components/person/EntityModal"

export function EntityCardDrawer({ novelId }: { novelId: string }) {
  const open = useEntityCardStore((s) => s.open)
  const breadcrumbs = useEntityCardStore((s) => s.breadcrumbs)
  const conceptPopup = useEntityCardStore((s) => s.conceptPopup)
  const close = useEntityCardStore((s) => s.close)
  const navigateTo = useEntityCardStore((s) => s.navigateTo)

  if (!open) return null

  const current = breadcrumbs[breadcrumbs.length - 1]
  if (!current) return null

  // 概念词条：不是实体档案，弹轻量概念卡（原交互保留）
  if (current.type === "concept") {
    return (
      <ConceptLayer
        data={conceptPopup}
        onNavigate={navigateTo}
        onClose={close}
      />
    )
  }

  return (
    <EntityModal
      novelId={novelId}
      type={current.type as "person" | "location" | "item" | "org"}
      name={current.name}
      onClose={close}
    />
  )
}

function ConceptLayer({
  data,
  onNavigate,
  onClose,
}: {
  data: { name: string; type?: string; description?: string; related?: { name: string; type: string }[] } | null
  onNavigate: (name: string, type: string) => void
  onClose: () => void
}) {
  // 概念词条详情仍在 store 的 conceptPopup 里（由外层页面填充）；此层仅占位
  if (!data) return null
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" onClick={onClose}>
      <div className="w-full max-w-sm rounded-xl border border-stone-200 bg-[#faf9f5] p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-2 flex items-center justify-between gap-3">
          <h4 className="font-display text-lg font-semibold text-stone-900">{data.name}</h4>
          <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[10px] text-stone-500">{data.type ?? "概念"}</span>
        </div>
        <p className="text-sm leading-7 text-stone-700">{data.description ?? "暂无描述"}</p>
        {data.related && data.related.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {data.related.map((r) => (
              <button
                key={`${r.type}:${r.name}`}
                className="rounded-full border border-stone-200 px-2 py-0.5 text-[11px] text-stone-500 hover:border-emerald-600 hover:text-emerald-700"
                onClick={() => onNavigate(r.name, r.type)}
              >
                {r.name}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
