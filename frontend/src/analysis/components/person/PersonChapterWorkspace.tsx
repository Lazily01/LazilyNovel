import { useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import {
  ArrowLeft,
  ChevronRight,
  Search,
  Users,
} from "lucide-react"
import type { PersonSummary } from "../../api/client"
import type { PersonProfile } from "../../api/types"
import { PersonContinuityCard } from "./PersonContinuityCard"
import "./person-chapter-workspace.css"

interface Props {
  bookTitle: string
  chapterLabel: string
  selected: string | null
  summary: PersonSummary | null
  profile: PersonProfile | null
  loading: boolean
  persons: PersonSummary[]
  chapterPersonNames: string[]
  onSelectPerson: (name: string) => void
  onOpenTimeline: () => void
  onOpenGraph: () => void
  onClose?: () => void
  /** 人物页主视图：直接嵌进内容区，不再以全屏浮层出现。 */
  embedded?: boolean
}

const ROLE_LABELS: Record<PersonSummary["role"], string> = {
  main: "主角",
  major: "重要",
  minor: "配角",
}

function personMeta(person: PersonSummary, inChapter: boolean): string {
  if (inChapter) return `${ROLE_LABELS[person.role]} · 本章出场`
  if (person.chapter_count === 0) return `${ROLE_LABELS[person.role]} · 设定人物`
  return `记忆人物 · ${person.chapter_count} 章`
}

export function PersonChapterWorkspace({
  bookTitle,
  chapterLabel,
  selected,
  summary,
  profile,
  loading,
  persons,
  chapterPersonNames,
  onSelectPerson,
  onOpenTimeline,
  onOpenGraph,
  onClose,
  embedded = false,
}: Props) {
  const [query, setQuery] = useState("")
  const closeButtonRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    if (embedded) return
    const previousOverflow = document.body.style.overflow
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    document.body.style.overflow = "hidden"
    closeButtonRef.current?.focus()

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose?.()
    }
    window.addEventListener("keydown", handleKeyDown)

    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener("keydown", handleKeyDown)
      requestAnimationFrame(() => previousFocus?.focus())
    }
  }, [embedded, onClose])

  const groups = useMemo(() => {
    const chapterNames = new Set(chapterPersonNames)
    const needle = query.trim().toLowerCase()
    const matched = persons.filter((person) => {
      if (!needle) return true
      return person.name.toLowerCase().includes(needle)
        || person.aliases.some((alias) => alias.toLowerCase().includes(needle))
    })
    return {
      chapter: matched.filter((person) => chapterNames.has(person.name) || person.name === selected),
      memory: matched.filter((person) => !chapterNames.has(person.name) && person.name !== selected),
      total: matched.length,
    }
  }, [chapterPersonNames, persons, query, selected])

  const workspace = (
    <div className="pcw-frame">
      {!embedded && (
        <header className="pcw-topbar">
          <div className="pcw-brand">
            <span className="pcw-brand-seal">懒</span>
            <div className="pcw-brand-copy">
              <strong>懒人写作</strong>
              <span>{bookTitle}</span>
            </div>
          </div>

          <div className="pcw-chapter-context">
            <strong>{chapterLabel}</strong>
            <span className="pcw-context-dot" />
            <span>{selected ?? "本章角色"}</span>
            <span className="pcw-context-dot" />
            <span>本章角色</span>
          </div>

          <nav className="pcw-view-switch" aria-label="写作区视图">
            <span>稿纸</span>
            <span className="is-active">本章角色</span>
            <span>关系</span>
          </nav>

          <button ref={closeButtonRef} className="pcw-back" type="button" onClick={onClose}>
            <ArrowLeft size={15} />
            回到稿纸
          </button>
        </header>
      )}

      <div className="pcw-workspace">
          <aside className="pcw-cast" aria-label="本章角色">
            <div className="pcw-cast-head">
              <div className="pcw-cast-title-row">
                <h1>本章角色</h1>
                <span>{groups.total} 人</span>
              </div>
              <p>{chapterLabel}内出现的人物，与仍在影响剧情的人物分开整理。</p>
            </div>

            <label className="pcw-search">
              <Search size={15} />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索人物或别名…"
                aria-label="搜索本章角色"
              />
            </label>

            <div className="pcw-cast-list">
              {groups.total === 0 && <p className="pcw-cast-empty">没有匹配的人物</p>}

              {groups.chapter.length > 0 && (
                <section className="pcw-cast-group">
                  <div className="pcw-group-head">
                    <span>本章角色</span>
                    <span>{groups.chapter.length} 人</span>
                  </div>
                  <div className="pcw-cast-items">
                    {groups.chapter.map((person) => (
                      <button
                        key={person.name}
                        type="button"
                        className={`pcw-cast-item${selected === person.name ? " is-active" : ""}`}
                        onClick={() => onSelectPerson(person.name)}
                      >
                        <span className="pcw-cast-avatar">{person.name.slice(0, 1)}</span>
                        <span className="pcw-cast-copy">
                          <strong>{person.name}<i /></strong>
                          <small>{personMeta(person, true)}</small>
                        </span>
                        <ChevronRight size={14} className="pcw-cast-arrow" />
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {groups.memory.length > 0 && (
                <section className="pcw-cast-group">
                  <div className="pcw-group-head">
                    <span>记忆人物</span>
                    <span>{groups.memory.length} 人</span>
                  </div>
                  <div className="pcw-cast-items">
                    {groups.memory.map((person) => (
                      <button
                        key={person.name}
                        type="button"
                        className={`pcw-cast-item pcw-cast-item--memory${selected === person.name ? " is-active" : ""}`}
                        onClick={() => onSelectPerson(person.name)}
                      >
                        <span className="pcw-cast-avatar">{person.name.slice(0, 1)}</span>
                        <span className="pcw-cast-copy">
                          <strong>{person.name}<i /></strong>
                          <small>{personMeta(person, false)}</small>
                        </span>
                        <ChevronRight size={14} className="pcw-cast-arrow" />
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </div>

            <div className="pcw-cast-foot">
              <div><Users size={14} />人物信息随正文证据持续更新</div>
              <p>未在本章正文出现的人物会进入「记忆人物」，不挤占本章角色位。</p>
            </div>
          </aside>

          <main className="pcw-record-shell">
            <div className="pcw-record-card">
              <PersonContinuityCard
                name={selected}
                summary={summary}
                profile={profile}
                loading={loading}
                live
                onSelectPerson={onSelectPerson}
                onOpenTimeline={onOpenTimeline}
                onOpenGraph={onOpenGraph}
              />
            </div>
          </main>
      </div>
    </div>
  )

  if (embedded) {
    return (
      <section className="pcw-page" aria-label={`${selected ?? "人物"}的本章角色工作台`}>
        {workspace}
      </section>
    )
  }

  return createPortal(
    <section
      className="pcw-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={`${selected ?? "人物"}的本章角色工作台`}
    >
      {workspace}
    </section>,
    document.body,
  )
}
