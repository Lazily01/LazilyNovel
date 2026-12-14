import { ArrowRight, Layers, Maximize2, Network, Shield, X } from "lucide-react"
import { WarmSelect } from "../shared/WarmSelect"
import { cn } from "../../lib/utils"

interface ToolbarOption {
  value: string
  label: string
}

interface RelationsHubToolbarProps {
  mode: "relations" | "factions"
  onModeSwitch: (next: "relations" | "factions") => void
  scope: "all" | "ego"
  onScopeChange: (next: "all" | "ego") => void
  showHulls: boolean
  hasClusters: boolean
  onToggleHulls: () => void
  pathOptions: ToolbarOption[]
  pathStart: string
  pathEnd: string
  onPathStartChange: (value: string) => void
  onPathEndChange: (value: string) => void
  onClearPath: () => void
  nodeCount: number
  edgeCount: number
  activePath: string[]
  groupCount: number
  onFitView: () => void
}

export function RelationsHubToolbar({
  mode,
  onModeSwitch,
  scope,
  onScopeChange,
  showHulls,
  hasClusters,
  onToggleHulls,
  pathOptions,
  pathStart,
  pathEnd,
  onPathStartChange,
  onPathEndChange,
  onClearPath,
  nodeCount,
  edgeCount,
  activePath,
  groupCount,
  onFitView,
}: RelationsHubToolbarProps) {
  return (
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2 min-[1440px]:gap-3 min-[1440px]:px-5 min-[1440px]:py-2.5">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="inline-flex rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-0.5" role="tablist" aria-label="画布视角">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "relations"}
            onClick={() => onModeSwitch("relations")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-[12px] font-medium transition",
              mode === "relations"
                ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-2xs"
                : "text-[var(--c-text-soft)] hover:text-[var(--c-text)]",
            )}
          >
            <Network size={13} className={mode === "relations" ? "text-[var(--c-brand)]" : ""} />
            人物关系图
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "factions"}
            onClick={() => onModeSwitch("factions")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-[12px] font-medium transition",
              mode === "factions"
                ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-2xs"
                : "text-[var(--c-text-soft)] hover:text-[var(--c-text)]",
            )}
          >
            <Shield size={13} className={mode === "factions" ? "text-[var(--c-brand)]" : ""} />
            势力阵营
          </button>
        </div>

        {mode === "relations" && (
          <>
            <div className="inline-flex rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-0.5">
              <button
                type="button"
                onClick={() => onScopeChange("all")}
                className={cn(
                  "rounded-md px-2.5 py-1 text-[12px] transition",
                  scope === "all"
                    ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-2xs"
                    : "text-[var(--c-text-soft)] hover:text-[var(--c-text)]",
                )}
              >
                全书全景
              </button>
              <button
                type="button"
                onClick={() => onScopeChange("ego")}
                className={cn(
                  "rounded-md px-2.5 py-1 text-[12px] transition",
                  scope === "ego"
                    ? "bg-[var(--c-surface)] font-semibold text-[var(--c-text)] shadow-2xs"
                    : "text-[var(--c-text-soft)] hover:text-[var(--c-text)]",
                )}
              >
                聚焦当前一度
              </button>
            </div>

            {hasClusters && (
              <button
                type="button"
                onClick={onToggleHulls}
                className={cn(
                  "inline-flex h-7 items-center gap-1 rounded-lg border px-2.5 text-[12px] transition",
                  showHulls
                    ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] font-medium text-[var(--c-brand-hover)]"
                    : "border-[var(--c-border)] bg-[var(--c-surface-soft)] text-[var(--c-text-soft)]",
                )}
                title="显示或隐藏势力与家庭聚簇底域"
              >
                <Layers size={12} />
                聚簇境界
              </button>
            )}

            {pathOptions.length >= 2 && (
              <div className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-2.5 py-1 text-[12px] text-[var(--c-text-soft)]">
                <span className="shrink-0 text-[11.5px] text-[var(--c-text-mute)]">关系链</span>
                <WarmSelect
                  value={pathStart}
                  onValueChange={onPathStartChange}
                  ariaLabel="关系链起点"
                  placeholder="选择起点"
                  className="min-w-[96px]"
                  options={[{ value: "", label: "选择起点" }, ...pathOptions]}
                />
                <ArrowRight size={12} className="shrink-0 text-[var(--c-text-mute)]" />
                <WarmSelect
                  value={pathEnd}
                  onValueChange={onPathEndChange}
                  ariaLabel="关系链终点"
                  placeholder="选择终点"
                  className="min-w-[96px]"
                  options={[{ value: "", label: "选择终点" }, ...pathOptions]}
                />
                {(pathStart || pathEnd) && (
                  <button
                    type="button"
                    onClick={onClearPath}
                    title="清除关系链高亮"
                    className="inline-flex size-5 items-center justify-center rounded hover:bg-[var(--c-surface)]"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
            )}
          </>
        )}
      </div>

      <div className="flex items-center gap-2.5">
        <span className="text-[12px] tabular-nums text-[var(--c-text-mute)]">
          {mode === "relations"
            ? `${nodeCount} 位人物 · ${edgeCount} 段连线${
                activePath.length > 0 ? ` · 路径 ${activePath.join(" → ")}` : ""
              }`
            : `${groupCount} 个有效团体`}
        </span>
        {mode === "relations" && (
          <button
            type="button"
            onClick={onFitView}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-[12px] text-[var(--c-text-soft)] transition hover:border-[var(--c-border-strong)] hover:text-[var(--c-text)]"
          >
            <Maximize2 size={12} />
            居中适配
          </button>
        )}
      </div>
    </div>
  )
}
