import { useRef, useState } from "react"
import { useNavigate, useSearchParams } from "react-router-dom"
import { ChevronDown, ChevronRight, MapPin, Sparkles } from "lucide-react"
import AppModal from "../../components/shared/AppModal"
import type { BookIndex, StoryEvent } from "../lib/worldIndex"
const CN_NUM = [
  "零",
  "一",
  "二",
  "三",
  "四",
  "五",
  "六",
  "七",
  "八",
  "九",
  "十",
  "十一",
  "十二",
  "十三",
  "十四",
  "十五",
  "十六",
  "十七",
  "十八",
  "十九",
  "二十",
  "廿一",
  "廿二",
  "廿三",
  "廿四",
  "廿五",
  "廿六",
  "廿七",
  "廿八",
  "廿九",
  "三十",
]
const hui = (ch: number) => `第${CN_NUM[ch] || ch}回`

export function ChapterEvents({ book, novelId }: { book: BookIndex; novelId: string }) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [modalEvents, setModalEvents] = useState<{ ch: number; evs: StoryEvent[] } | null>(null)
  const [derivedExpanded, setDerivedExpanded] = useState(false)
  const drawerBodyRef = useRef<HTMLDivElement>(null)
  const hiddenTypeSet = new Set(book.hidden)
  const chapters = book.rows.filter((r) => r.events.length)
  if (!chapters.length) return null
  // 本章事件 Side Peek 抽屉：主剧情事件与衍生记录（登场/物品交接）分层呈现，不截断、不重复关闭按钮
  const modalStoryEvents = modalEvents ? modalEvents.evs.filter((e) => !hiddenTypeSet.has(e.type)) : []
  const modalDerivedEvents = modalEvents ? modalEvents.evs.filter((e) => hiddenTypeSet.has(e.type)) : []
  const eventModal = modalEvents ? (
    <AppModal
      variant="drawer"
      size="xl"
      className="popup-entity"
      initialFocusRef={drawerBodyRef}
      title={`${hui(modalEvents.ch)} · 本章事件`}
      description={
        modalStoryEvents.length > 0
          ? `${modalStoryEvents.length} 条剧情事件${modalDerivedEvents.length > 0 ? ` · 含 ${modalDerivedEvents.length} 条登场/物品变动` : ""}`
          : `${modalDerivedEvents.length} 条角色登场与物品记录`
      }
      onClose={() => setModalEvents(null)}
    >
      <div
        ref={drawerBodyRef}
        tabIndex={-1}
        className="min-h-0 flex-1 overflow-y-auto space-y-5 px-6 py-5 pb-10 outline-none"
      >
        {modalStoryEvents.length > 0 && (
          <ol className="space-y-3" aria-label="本章剧情事件">
            {modalStoryEvents.map((e, i) => {
              const showType = Boolean(e.type && e.type !== "其他")
              return (
                <li
                  key={e.id ?? `${i}-${e.summary}`}
                  className="relative rounded-xl border p-3.5 border-[var(--c-border)] bg-[var(--c-surface-soft)]/55"
                >
                  <div className="flex items-start gap-2.5">
                    <span className="mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] text-[10.5px] font-semibold tabular-nums text-[var(--c-text-soft)]">
                      {String(i + 1).padStart(2, "0")}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-[13.5px] font-medium leading-relaxed text-[var(--c-text)]">
                        {e.is_major && (
                          <span className="mr-1.5 inline-flex items-center gap-0.5 rounded-full bg-[var(--c-brand-faint)] px-2 py-px text-[10.5px] font-semibold text-[var(--c-brand-hover)]">
                            <Sparkles size={10} />
                            重大
                          </span>
                        )}
                        {e.summary}
                      </p>

                      {e.evidence && (
                        <blockquote className="mt-2 border-l-2 border-[var(--c-brand-soft)] pl-2.5 text-[12px] leading-relaxed text-[var(--c-text-soft)]">
                          “{e.evidence}”
                        </blockquote>
                      )}

                      {(showType ||
                        e.emotional_tone ||
                        e.location ||
                        (e.participants && e.participants.length > 0)) && (
                        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                          {showType && (
                            <span className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[var(--c-text-soft)]">
                              {e.type}
                            </span>
                          )}
                          {e.emotional_tone && (
                            <span className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[var(--c-text-soft)]">
                              {e.emotional_tone}
                            </span>
                          )}
                          {e.location && (
                            <span className="inline-flex items-center gap-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[var(--c-text-soft)]">
                              <MapPin size={10} className="text-[var(--c-text-mute)]" />
                              {e.location}
                            </span>
                          )}
                          {e.participants?.map((person) => (
                            <button
                              key={person}
                              type="button"
                              onClick={() => {
                                setModalEvents(null)
                                navigate(`/persons/${novelId}?person=${encodeURIComponent(person)}`)
                              }}
                              title={`查看「${person}」人物档案`}
                              className="rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[var(--c-text-soft)] transition hover:border-[var(--c-brand)] hover:text-[var(--c-brand-hover)]"
                            >
                              {person}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </li>
              )
            })}
          </ol>
        )}

        {modalDerivedEvents.length > 0 && (
          <section className="rounded-xl border border-dashed border-[var(--c-border)] bg-[var(--c-surface-soft)]/35">
            <button
              type="button"
              onClick={() => setDerivedExpanded((v) => !v)}
              aria-expanded={derivedExpanded}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-[12px] font-medium text-[var(--c-text-soft)] transition hover:text-[var(--c-text)]"
            >
              <span>角色登场与物品变动（{modalDerivedEvents.length} 条）</span>
              {derivedExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
            {derivedExpanded && (
              <div className="divide-y divide-dashed divide-[var(--c-border)] border-t border-dashed border-[var(--c-border)] px-3.5 py-1.5">
                {modalDerivedEvents.map((e, i) => (
                  <div
                    key={e.id ?? `d-${i}-${e.summary}`}
                    className="flex items-center justify-between gap-3 py-2 text-[12px]"
                  >
                    <span className="min-w-0 flex-1 text-[var(--c-text)]">{e.summary}</span>
                    <span className="shrink-0 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-px text-[10.5px] text-[var(--c-text-mute)]">
                      {e.type}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}
      </div>
    </AppModal>
  ) : null

  return (
    <>
      <details className="event-list" open={!book.threads.length || params.get("events") === "open"}>
        <summary>章节事件 · {chapters.length} 章</summary>
        <div className="nlist">
          {chapters.map((row) => {
            const story = row.events.filter((e) => !hiddenTypeSet.has(e.type))
            return (
              <button
                key={row.number}
                onClick={() => {
                  setDerivedExpanded(!story.length)
                  setModalEvents({ ch: row.number, evs: row.events })
                }}
              >
                <span>
                  {hui(row.number)} {story[0]?.summary || row.title}
                </span>
                <small>{story.length} 条剧情</small>
              </button>
            )
          })}
        </div>
      </details>
      {eventModal}
    </>
  )
}
