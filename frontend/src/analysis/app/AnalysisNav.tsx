/**
 * 世界观单书沉浸式顶栏导航（6 大主功能收口版）。
 *
 * 2026-12 共识重设计：
 * 旧版外层 Sidebar(208px) + 第二层 NavRail(212px) + 内部列表栏导致 1280px 五栏挤压。
 * 现收口为单行 50px 顶部工作室导航条（6 个顶级模块），子页面路径保持兼容：
 *   全书概览 (/overview, 含文风 /style)
 *   作品大纲 (/chapmap, 含章行场景 /scenes)
 *   人物档案 (/persons)
 *   关系与势力 (/graph, 含势力阵营 /factions)
 *   剧情与伏笔 (/foreshadowing, 含冲突 /conflicts & 时间线 /timeline)
 *   世界百科 (/encyclopedia, 含地点层级 /hub)
 */
import type { LucideIcon } from "lucide-react"
import {
  BookMarked,
  Clock3,
  Flag,
  Globe2,
  LayoutDashboard,
  ListTree,
  MapPin,
  Network,
  Palette,
  RefreshCw,
  Shield,
  Users,
} from "lucide-react"
import { cn } from "@/lib/utils"

export interface NavItem {
  key: string
  label: string
  path: string
  icon: LucideIcon
}

export interface NavGroup {
  label: string
  items: NavItem[]
}

export const STUDIO_TABS: NavItem[] = [
  { key: "overview", label: "全书概览", path: "/overview", icon: LayoutDashboard },
  { key: "chapmap", label: "作品大纲", path: "/chapmap", icon: ListTree },
  { key: "persons", label: "人物档案", path: "/persons", icon: Users },
  { key: "graph", label: "关系与势力", path: "/graph", icon: Network },
  { key: "foreshadowing", label: "剧情与伏笔", path: "/foreshadowing", icon: Flag },
  { key: "encyclopedia", label: "世界百科", path: "/encyclopedia", icon: BookMarked },
]

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "总览",
    items: [{ key: "overview", label: "全书概览", path: "/overview", icon: LayoutDashboard }],
  },
  {
    label: "人物与势力",
    items: [
      { key: "persons", label: "人物档案", path: "/persons", icon: Users },
      { key: "graph", label: "关系图谱", path: "/graph", icon: Network },
      { key: "factions", label: "组织势力", path: "/factions", icon: Shield },
    ],
  },
  {
    label: "世界与百科",
    items: [
      { key: "encyclopedia", label: "全书百科", path: "/encyclopedia", icon: BookMarked },
      { key: "hub", label: "地点世界", path: "/hub", icon: Globe2 },
    ],
  },
  {
    label: "剧情与伏笔",
    items: [
      { key: "foreshadowing", label: "伏笔与冲突", path: "/foreshadowing", icon: Flag },
      { key: "timeline", label: "剧情时间线", path: "/timeline", icon: Clock3 },
    ],
  },
  {
    label: "创作技法",
    items: [
      { key: "chapmap", label: "作品大纲", path: "/chapmap", icon: ListTree },
      { key: "scenes", label: "场景剧本", path: "/scenes", icon: MapPin },
      { key: "style", label: "文风指纹", path: "/style", icon: Palette },
    ],
  },
  {
    label: "数据同步",
    items: [{ key: "analysis", label: "记忆同步", path: "/analysis", icon: RefreshCw }],
  },
]

const STUDIO_ALIAS: Record<string, string> = {
  overview: "overview",
  style: "overview",
  chapmap: "chapmap",
  scenes: "chapmap",
  persons: "persons",
  graph: "graph",
  factions: "graph",
  foreshadowing: "foreshadowing",
  conflicts: "foreshadowing",
  timeline: "foreshadowing",
  encyclopedia: "encyclopedia",
  hub: "encyclopedia",
}

/** 由 pathname 首段精确匹配模块键（保留对旧路由及子路由的高亮语义） */
export function activeNavKey(pathname: string): string {
  const first = "/" + (pathname.split("/").filter(Boolean)[0] ?? "")
  if (first === "/conflicts") return "foreshadowing"
  for (const group of NAV_GROUPS) {
    for (const item of group.items) {
      if (item.path === first) return item.key
    }
  }
  return ""
}

/** 映射子路由到 6 个顶栏工作室页签 */
export function activeStudioTab(pathname: string): string {
  const key = activeNavKey(pathname)
  return STUDIO_ALIAS[key] ?? ""
}

interface StudioTopTabsProps {
  activeTab: string
  onNavigate: (path: string) => void
}

/** 50px 单书沉浸式顶栏中部 6 页签导航 */
export function StudioTopTabs({ activeTab, onNavigate }: StudioTopTabsProps) {
  return (
    <nav className="flex h-full shrink-0 items-stretch gap-0 min-[1440px]:gap-0.5 min-[1560px]:gap-1" aria-label="世界观工作台导航">
      {STUDIO_TABS.map((item) => {
        const active = activeTab === item.key
        const Icon = item.icon
        return (
          <button
            key={item.key}
            type="button"
            onClick={() => onNavigate(item.path)}
            aria-current={active ? "page" : undefined}
            className={cn(
              "relative flex shrink-0 items-center gap-1 whitespace-nowrap px-2 text-[12px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--c-brand)]/35 min-[1440px]:gap-1.5 min-[1440px]:px-2.5 min-[1440px]:text-[12.5px] min-[1560px]:px-3 min-[1560px]:text-[13px]",
              active
                ? "font-semibold text-[var(--c-text)]"
                : "text-[var(--c-text-soft)] hover:text-[var(--c-text)]",
            )}
          >
            <Icon
              size={14}
              className={cn("shrink-0", active ? "text-[var(--c-brand)]" : "text-[var(--c-text-mute)]")}
            />
            <span>{item.label}</span>
            {active && (
              <span
                className="absolute inset-x-2 bottom-0 h-[2px] rounded-t-full bg-[var(--c-brand)]"
                aria-hidden="true"
              />
            )}
          </button>
        )
      })}
    </nav>
  )
}
