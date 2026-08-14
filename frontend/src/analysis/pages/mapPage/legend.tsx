/** MapPage 图例：icon → 中文标签映射 + 图例折叠面板。 */
import { cn } from "@/lib/utils"

export const ICON_LEGEND: { icon: string; label: string }[] = [
  { icon: "capital", label: "都城" },
  { icon: "city", label: "城市" },
  { icon: "town", label: "城镇" },
  { icon: "village", label: "村庄" },
  { icon: "camp", label: "营地" },
  { icon: "mountain", label: "山脉" },
  { icon: "forest", label: "森林" },
  { icon: "water", label: "水域" },
  { icon: "desert", label: "沙漠" },
  { icon: "island", label: "岛屿" },
  { icon: "temple", label: "寺庙" },
  { icon: "palace", label: "宫殿" },
  { icon: "cave", label: "洞穴" },
  { icon: "tower", label: "塔楼" },
  { icon: "gate", label: "关隘" },
  { icon: "portal", label: "传送门" },
  { icon: "ruins", label: "废墟" },
  { icon: "sacred", label: "圣地" },
  { icon: "generic", label: "其他" },
]

interface LegendProps {
  open: boolean
  usedIcons: Set<string>
  onToggle: () => void
}

export function MapLegend({ open, usedIcons, onToggle }: LegendProps) {
  return (
    <div className="rounded-lg border bg-background/90 p-2">
      <button
        onClick={onToggle}
        className="text-muted-foreground flex items-center gap-1 text-[10px] hover:text-foreground"
      >
        图例 {open ? "▾" : "▸"}
      </button>
      {open && (
        <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-0.5">
          {ICON_LEGEND.filter((item) => usedIcons.has(item.icon)).map((item) => (
            <div key={item.icon} className="flex items-center gap-1.5 text-xs">
              <img
                src={`/map-icons/${item.icon}.svg`}
                alt={item.label}
                className={cn("size-3.5 opacity-60")}
                style={{ filter: "invert(0.4)" }}
              />
              {item.label}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
