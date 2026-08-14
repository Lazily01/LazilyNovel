/** 人物轨迹面板：右侧「人物轨迹」Tab——人物选择 + 轨迹播放 + 逐站时间线。 */
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import type { TrajectoryPoint } from "@/api/types"

interface TrajectoryPanelProps {
  personList: string[]
  selectedPerson: string | null
  trajectories: Record<string, TrajectoryPoint[]>
  selectedTrajectory: TrajectoryPoint[]
  playing: boolean
  playIndex: number
  playSpeed: number
  stayDurations: Map<string, number>
  onSelectPerson: (person: string | null) => void
  onPlay: () => void
  onStop: () => void
  onSpeedChange: (ms: number) => void
  onSeek: (index: number) => void
  onLocationClick: (location: string) => void
}

const SPEED_OPTIONS = [
  { label: "×0.5", ms: 1200 },
  { label: "×1", ms: 800 },
  { label: "×2", ms: 400 },
] as const

export function TrajectoryPanel({
  personList,
  selectedPerson,
  trajectories,
  selectedTrajectory,
  playing,
  playIndex,
  playSpeed,
  stayDurations,
  onSelectPerson,
  onPlay,
  onStop,
  onSpeedChange,
  onSeek,
  onLocationClick,
}: TrajectoryPanelProps) {
  if (personList.length === 0) {
    return <p className="text-muted-foreground text-xs">暂无轨迹数据</p>
  }

  return (
    <div className="p-3">
      {/* Person selector */}
      <div className="space-y-1 mb-3 max-h-48 overflow-auto">
        {personList.map((person) => (
          <button
            key={person}
            className={cn(
              "w-full text-left text-xs px-2 py-1.5 rounded-md hover:bg-muted/50 transition-colors",
              selectedPerson === person &&
                "bg-primary/10 text-primary font-medium",
            )}
            onClick={() =>
              onSelectPerson(selectedPerson === person ? null : person)
            }
          >
            <span>{person}</span>
            <span className="text-muted-foreground ml-1">
              ({trajectories[person]?.length ?? 0}站)
            </span>
          </button>
        ))}
      </div>

      {/* Selected trajectory with playback */}
      {selectedPerson && selectedTrajectory.length > 0 && (
        <div className="border-t pt-3">
          <div className="flex items-center justify-between mb-2">
            <h4 className="text-xs font-medium">
              {selectedPerson} ({selectedTrajectory.length}站)
            </h4>
            <div className="flex gap-1 items-center">
              {playing ? (
                <Button variant="outline" size="xs" onClick={onStop}>
                  停止
                </Button>
              ) : (
                <Button variant="outline" size="xs" onClick={onPlay}>
                  播放
                </Button>
              )}
              {/* Speed control */}
              <div className="flex border rounded-md overflow-hidden ml-1">
                {SPEED_OPTIONS.map(({ label, ms }) => (
                  <button
                    key={ms}
                    className={cn(
                      "px-1.5 py-0.5 text-[10px] transition-colors",
                      playSpeed === ms
                        ? "bg-primary text-primary-foreground"
                        : "hover:bg-muted",
                    )}
                    onClick={() => onSpeedChange(ms)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Progress bar during playback */}
          {(playing || playIndex > 0) && (
            <div className="mb-2">
              <input
                type="range"
                min={0}
                max={selectedTrajectory.length - 1}
                value={playIndex}
                onChange={(e) => {
                  onStop()
                  onSeek(Number(e.target.value))
                }}
                className="w-full h-1 accent-primary"
              />
              <div className="flex justify-between text-[10px] text-muted-foreground">
                <span>Ch.{selectedTrajectory[0]?.chapter}</span>
                <span>
                  Ch.{selectedTrajectory[selectedTrajectory.length - 1]?.chapter}
                </span>
              </div>
            </div>
          )}

          <div className="space-y-0">
            {selectedTrajectory.map((point, i) => {
              const isVisible = i <= playIndex || (!playing && playIndex === 0)
              const isCurrent = playing && i === playIndex
              const stays = stayDurations.get(point.location) ?? 0

              return (
                <div
                  key={`${i}-${point.chapter}-${point.location}`}
                  className={cn(
                    "flex items-start gap-2 transition-opacity",
                    !isVisible && "opacity-20",
                  )}
                >
                  {/* Timeline dot + line */}
                  <div className="flex flex-col items-center">
                    <div
                      className={cn(
                        "rounded-full flex-shrink-0 transition-all",
                        isCurrent
                          ? "size-3 bg-amber-500 ring-2 ring-amber-300"
                          : stays >= 3
                            ? "size-2.5 bg-primary"
                            : "size-2 bg-primary",
                        i === 0 && !isCurrent && "ring-2 ring-primary/30",
                      )}
                    />
                    {i < selectedTrajectory.length - 1 && (
                      <div className="w-px h-5 bg-border" />
                    )}
                  </div>

                  {/* Content */}
                  <div className="flex-1 -mt-0.5 pb-1">
                    <span
                      className={cn(
                        "text-xs hover:underline cursor-pointer",
                        isCurrent && "font-bold text-amber-600",
                      )}
                      onClick={() => onLocationClick(point.location)}
                    >
                      {point.location}
                    </span>
                    <span className="text-[10px] text-muted-foreground ml-1">
                      Ch.{point.chapter}
                    </span>
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
