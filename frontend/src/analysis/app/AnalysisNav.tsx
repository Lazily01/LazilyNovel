/**
 * 世界观内导航（信息架构归组版）。
 *
 * 设计决策（2026-09 UI 改版）：
 * 旧版 9 个平级顶部 tab 按技术功能组织，与作者心智不匹配——作者想的是
 * 「我的人物 → 我的世界 → 我的线索 → 我的创作 → 数据」，不是 9 个并列名词。
 * 归组后：
 *   总概 ｜ 人物与关系（人物/关系图/势力）｜ 世界设定（百科/地图）
 *   ｜ 剧情线索（伏笔/冲突/时间线）｜ 创作（大纲规划/场景库/文风指纹）｜ 数据（分析控制台）
 *
 * 同时把原「实验室专属」三个页面（chapmap/style/scenes）收进「创作」组，
 * 不再只能靠 /world/:id?tab= 直达；分析控制台（原 /analysis 引导页）进「数据」组。
 *
 * 路由路径全部不变，AnalysisWorkspace 的 MemoryRouter 无需改动。
 * 桌面端（md+）渲染左侧竖排 NavRail；小屏渲染横向滚动 NavBar。
 */
import type { LucideIcon } from "lucide-react"
import {
  BookMarked,
  Clapperboard,
  Crown,
  Database,
  Flag,
  History,
  LayoutDashboard,
  ListMusic,
  ListTree,
  Map as MapIcon,
  PenLine,
  Share2,
  TriangleAlert,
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

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "总览",
    items: [{ key: "overview", label: "总概", path: "/overview", icon: LayoutDashboard }],
  },
  {
    label: "人物与关系",
    items: [
      { key: "persons", label: "人物", path: "/persons", icon: Users },
      { key: "graph", label: "关系图", path: "/graph", icon: Share2 },
      { key: "factions", label: "势力", path: "/factions", icon: Crown },
    ],
  },
  {
    label: "世界设定",
    items: [
      { key: "encyclopedia", label: "百科", path: "/encyclopedia", icon: BookMarked },
      { key: "map", label: "地图", path: "/map", icon: MapIcon },
    ],
  },
  {
    label: "剧情线索",
    items: [
      { key: "foreshadowing", label: "伏笔", path: "/foreshadowing", icon: Flag },
      { key: "conflicts", label: "冲突", path: "/conflicts", icon: TriangleAlert },
      { key: "timeline", label: "时间线", path: "/timeline", icon: History },
    ],
  },
  {
    label: "创作",
    items: [
      { key: "chapmap", label: "大纲规划", path: "/chapmap", icon: ListTree },
      { key: "scenes", label: "场景库", path: "/scenes", icon: Clapperboard },
      { key: "style", label: "文风指纹", path: "/style", icon: PenLine },
      { key: "docs", label: "节拍与确认", path: "/docs", icon: ListMusic },
    ],
  },
  {
    label: "数据",
    items: [{ key: "analysis", label: "分析控制台", path: "/analysis", icon: Database }],
  },
]

/** 由 pathname 首段精确匹配激活项（嵌套路径如 /analysis/{id}/map 不会误亮多个 tab） */
export function activeNavKey(pathname: string): string {
  const first = "/" + (pathname.split("/").filter(Boolean)[0] ?? "")
  for (const group of NAV_GROUPS) {
    for (const item of group.items) {
      if (item.path === first) return item.key
    }
  }
  return ""
}

interface NavProps {
  novelId: string
  activeKey: string
  onNavigate: (path: string) => void
}

/** 桌面端：分组竖排导航（置于 AnalysisLayout 左栏） */
export function NavRail({ activeKey, onNavigate }: NavProps) {
  return (
    <nav className="flex-1 overflow-y-auto px-2.5 py-4">
      <div className="space-y-4">
        {NAV_GROUPS.map((group) => (
          <div key={group.label}>
            <div className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-stone-400">
              {group.label}
            </div>
            <div className="space-y-0.5">
              {group.items.map((item) => {
                const active = activeKey === item.key
                const Icon = item.icon
                return (
                  <button
                    key={item.key}
                    onClick={() => onNavigate(item.path)}
                    className={cn(
                      "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-all",
                      active
                        ? "bg-emerald-50 font-semibold text-emerald-800"
                        : "text-stone-600 hover:bg-stone-50 hover:text-stone-900",
                    )}
                  >
                    <Icon
                      size={15}
                      className={cn("shrink-0", active ? "text-emerald-600" : "text-stone-400")}
                    />
                    <span className="truncate">{item.label}</span>
                    {active && <span className="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--c-brand)]" />}
                  </button>
                )
              })}
            </div>
          </div>
        ))}
      </div>
    </nav>
  )
}

/** 小屏：横向滚动 chips（组间以竖线分隔） */
export function NavBar({ activeKey, onNavigate }: NavProps) {
  return (
    <nav className="flex items-center gap-1 overflow-x-auto px-3 py-2">
      {NAV_GROUPS.map((group, gi) => (
        <div key={group.label} className="flex shrink-0 items-center gap-1">
          {gi > 0 && <span className="mx-1.5 h-4 w-px shrink-0 bg-stone-200" aria-hidden />}
          {group.items.map((item) => {
            const active = activeKey === item.key
            const Icon = item.icon
            return (
              <button
                key={item.key}
                onClick={() => onNavigate(item.path)}
                className={cn(
                  "flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-[12px] transition",
                  active
                    ? "bg-emerald-50 font-semibold text-emerald-800"
                    : "text-stone-600 hover:bg-stone-50 hover:text-stone-900",
                )}
              >
                <Icon size={13} className={active ? "text-emerald-600" : "text-stone-400"} />
                {item.label}
              </button>
            )
          })}
        </div>
      ))}
    </nav>
  )
}
