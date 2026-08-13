import { useParams } from "react-router-dom"
import ForeshadowingPanel from "../../components/writePage/ForeshadowingPanel"

/**
 * 伏笔页：复用主应用的 ForeshadowingPanel（数据源是主应用 Neo4j 图谱，
 * 走 /api/stories/{id}/foreshadowing），在设定工作台里作为独立 Tab。
 */
export default function ForeshadowingPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const storyId = Number(novelId)
  if (!Number.isFinite(storyId) || storyId <= 0) return null

  return (
    <div className="h-full overflow-y-auto p-4">
      <div className="mx-auto max-w-3xl">
        <ForeshadowingPanel storyId={storyId} />
      </div>
    </div>
  )
}
