/**
 * GroupPage — 世界观栏目聚合页（页内Tab）
 * 2026-09-10（PM合并）：侧边/顶部导航收敛为 5 大栏目，
 * 子视图用页内 Tab：
 *   人物与关系 /persons  → 人物 | 关系图
 *   世界设定 /encyclopedia → 百科 | 地图
 *   剧情线索 /foreshadowing → 伏笔 | 冲突 | 时间线
 * 旧直达路由（/graph /map /conflicts /timeline）复用本组件 initial 定位 Tab。
 */
import { useEffect, useState, type ComponentType } from "react"
import { cn } from "@/lib/utils"

export interface GroupTab {
  key: string
  label: string
  component: ComponentType
}

interface Props {
  tabs: GroupTab[]
  initial: string
}

export function GroupPage({ tabs, initial }: Props) {
  const [active, setActive] = useState(initial)
  // 旧直达路由（/graph /map /conflicts /timeline）复用同一个 GroupPage 实例，
  // React 不会因 props 变化重建 state —— 不同步就成了「URL 变了、Tab 还停在旧的」。
  useEffect(() => {
    setActive(initial)
  }, [initial])
  const Comp = (tabs.find((t) => t.key === active) ?? tabs[0])?.component
  return (
    <div>
      {/* 栏内 Tab（下划线式，与总概/人物弹窗一致） */}
      <div className="flex items-center gap-1 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-4 pt-2">
        {tabs.map((t) => (
          <button
            key={t.key}
            className={cn(
              "relative px-3 py-2 text-[13px] font-semibold transition-colors",
              active === t.key ? "text-[var(--c-brand-hover)]" : "text-[var(--c-text-mute)] hover:text-[var(--c-text)]",
            )}
            onClick={() => setActive(t.key)}
          >
            {t.label}
            {active === t.key && (
              <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-[var(--c-brand)]" />
            )}
          </button>
        ))}
      </div>
      <Comp />
    </div>
  )
}
