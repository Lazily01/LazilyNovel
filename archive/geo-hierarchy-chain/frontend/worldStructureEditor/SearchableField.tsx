import { useEffect, useMemo, useRef, useState } from "react"
import { cn } from "@/lib/utils"
import { TIER_LABELS } from "./constants"

interface Props {
  label: string
  value: string
  options: string[]
  onChange: (value: string) => void
  tierMap?: Record<string, string>
  parentMap?: Record<string, string>
}

export default function SearchableField({
  label,
  value,
  options,
  onChange,
  tierMap,
  parentMap,
}: Props) {
  const [open, setOpen] = useState(false)
  const [inputValue, setInputValue] = useState("")
  const containerRef = useRef<HTMLDivElement>(null)

  const filtered = useMemo(() => {
    const TIER_RANK: Record<string, number> = {
      world: 0, continent: 1, kingdom: 2, region: 3, city: 4, site: 5, building: 6,
    }
    let list: string[]
    if (!inputValue) {
      list = options.slice(0, 50)
    } else {
      const q = inputValue.toLowerCase()
      list = options.filter((o) => o.toLowerCase().includes(q)).slice(0, 50)
    }
    // Sort by tier (bigger entities first) when tierMap available
    if (tierMap) {
      list.sort((a, b) => (TIER_RANK[tierMap[a] ?? "site"] ?? 5) - (TIER_RANK[tierMap[b] ?? "site"] ?? 5))
    }
    return list
  }, [options, inputValue, tierMap])

  // Close on click outside
  useEffect(() => {
    if (!open) return
    function handleClick(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener("mousedown", handleClick)
    return () => document.removeEventListener("mousedown", handleClick)
  }, [open])

  return (
    <div className="flex items-center gap-2" ref={containerRef}>
      <span className="text-xs text-muted-foreground w-10 flex-shrink-0">{label}</span>
      <div className="relative flex-1">
        <button
          type="button"
          className="flex h-7 w-full items-center justify-between rounded-md border bg-background px-2 text-xs hover:bg-muted/50"
          onClick={() => { setOpen(!open); setInputValue("") }}
        >
          <span className="truncate">{value || "无"}</span>
          <span className="text-muted-foreground ml-1">▾</span>
        </button>

        {open && (
          <div className="absolute top-8 left-0 right-0 z-50 rounded-md border bg-popover shadow-md">
            <input
              autoFocus
              type="text"
              placeholder="输入搜索..."
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              className="w-full border-b px-2 py-1.5 text-xs bg-transparent outline-none"
            />
            <div className="max-h-40 overflow-y-auto">
              {filtered.length === 0 && (
                <div className="px-2 py-2 text-xs text-muted-foreground">无匹配</div>
              )}
              {filtered.map((opt) => {
                const tier = tierMap?.[opt]
                const tierLabel = tier ? (TIER_LABELS[tier] ?? tier) : ""
                // Build parent chain for this option
                let chainStr = ""
                if (parentMap) {
                  const parts: string[] = []
                  let cur = opt
                  const visited = new Set<string>()
                  while (parentMap[cur] && !visited.has(cur)) {
                    visited.add(cur)
                    cur = parentMap[cur]
                    parts.push(cur)
                  }
                  if (parts.length > 0) chainStr = "⊂ " + parts.reverse().join(" > ")
                }
                return (
                  <button
                    key={opt}
                    type="button"
                    className={cn(
                      "w-full text-left px-2 py-1.5 text-xs hover:bg-muted/60 transition-colors",
                      opt === value && "bg-primary/10 text-primary font-medium",
                    )}
                    onClick={() => { onChange(opt); setOpen(false) }}
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="truncate">{opt}</span>
                      {tierLabel && (
                        <span className="text-[9px] px-1 py-0.5 rounded bg-muted text-muted-foreground flex-shrink-0">
                          {tierLabel}
                        </span>
                      )}
                    </div>
                    {chainStr && (
                      <div className="text-[10px] text-muted-foreground/60 mt-0.5 truncate">
                        {chainStr}
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
