import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { ArrowRight, BookOpen, ChevronRight, ListChecks } from "lucide-react"
import HealthReportModal from "../../../components/health/HealthReportModal"
import "../../../components/health/health.css"
import { threadPath, useBookIndex, narrativeEvents } from "../../lib/worldIndex"
import type { PersonSummary } from "../../api/client"
import { BookNotice, useChapterText } from "./BookReader"

export function OverviewDesk({
  id,
  title,
  persons,
  analyzed,
  total,
}: {
  id: string
  title?: string
  persons: PersonSummary[]
  analyzed: number
  total: number
}) {
  const { book, retry } = useBookIndex(id)
  const nav = useNavigate()
  const [check, setCheck] = useState<string | null>(null)
  const written = book?.rows.filter((r) => r.state === "written") ?? []
  const latest = written.at(-1)
  const text = useChapterText(id, latest && !latest.actual ? latest.number : 0)
  if (!book) return <p className="book-notice">正在整理全书记录…</p>
  const next = book.rows.find((c) => c.state !== "written")
  const visible = book.rows.slice(
    Math.max(0, book.rows.indexOf(latest ?? book.rows[0]) - 4),
    Math.max(6, book.rows.indexOf(latest ?? book.rows[0]) + 2),
  )
  const report = book.health
  const alerts = report
    ? [...report.characters, ...report.foreshadowing, ...report.chapters]
        .filter((r) => r.level === "red" || r.level === "yellow")
        .sort((a, b) => Number(b.level === "red") - Number(a.level === "red"))
    : []
  const pending = book.threads.filter((t) => t.status === "pending")
  const toChapter = (n: number) => nav("/chapmap/" + id + "?chapter=" + n)
  const cast = persons.slice().sort((a, b) => b.last_chapter - a.last_chapter || b.chapter_count - a.chapter_count)
  return (
    <div className="world-book">
      <BookNotice book={book} retry={retry} />
      <div className="bar">
        <small>
          已写 {written.length} 章 · 草稿 {book.rows.filter((r) => r.state === "draft").length} 章
          {report && " · 目标 " + report.summary.target_words.toLocaleString() + " 字 / 章"}
        </small>
        <button onClick={() => nav("/analysis/" + id)}>
          已分析 {analyzed} / {total} 章<ChevronRight />
        </button>
      </div>
      <div className="home">
        <div className="stack">
          <section className="sheet">
            <div className="page-intro">
              <img src="/assets/ip/popups/panda-review.png" alt="懒懒" />
              <div className="subline">
                <BookOpen />
                {latest ? "最近写到" : "创作起点"}
              </div>
              <h1>
                {latest ? "第 " + latest.number + " 章 " + latest.title : title || "准备开篇"}
                {latest && <span>{latest.words.toLocaleString()} 字</span>}
              </h1>
              <p className="short-copy" title={latest?.actual}>
                {latest?.actual ||
                  text?.text?.slice(-130) ||
                  (latest ? "尚未整理本章事件。" : next?.plan || "暂无正文，可先查看创作设定。")}
              </p>
            </div>
            {!!visible.length && (
              <div
                className="track"
                style={{ gridTemplateColumns: "repeat(" + visible.length + ", minmax(0,1fr))" }}
              >
                {visible.map((c) => (
                  <button
                    className={"chapter " + (latest === c ? "active" : c.state !== "written" ? "unwritten" : "")}
                    key={c.number}
                    title={c.title}
                    onClick={() => toChapter(c.number)}
                  >
                    <b>{String(c.number).padStart(2, "0")}</b>
                    <span>{c.title || "第 " + c.number + " 章"}</span>
                  </button>
                ))}
              </div>
            )}
            <div className="next">
              {next ? (
                <>
                  <span className="tag">
                    {next.state === "draft" ? "疑似草稿" : next.state === "empty" ? "空章" : "计划"}
                  </span>
                  <b>
                    第 {next.number} 章 {next.title}
                  </b>
                  <span className="grow sub">{next.words > 0 && next.words + " 字"}</span>
                  <button className="primary" onClick={() => toChapter(next.number)}>
                    {next.state === "draft" ? "查看草稿" : "查看下一章"}
                    <ArrowRight />
                  </button>
                </>
              ) : (
                <button className="brown" onClick={() => nav("/chapmap/" + id)}>
                  查看作品大纲
                  <ArrowRight />
                </button>
              )}
            </div>
          </section>
          <section className="sheet">
            <div className="heading">
              <h2>
                续写前核对 {report && <span className="tag">{alerts.length + report.gaps.length} 项待看</span>}
              </h2>
              <button className="brown" onClick={() => setCheck("")}>
                <ListChecks />
                逐项核对
              </button>
            </div>
            <div className="rows">
              {alerts.slice(0, 3).map((r, i) => (
                <button
                  key={i}
                  className="rowlink health-row"
                  onClick={() => setCheck(r.name || r.seed || "words-" + r.number)}
                >
                  <span className="tag">{r.name ? "人物" : r.seed ? "伏笔" : "篇幅"}</span>
                  <span className="grow">
                    <b>{r.name || r.seed || "第 " + r.number + " 章"}</b>
                    <small>
                      {r.label}
                      {r.candidate ? " · " + r.candidate : ""}
                    </small>
                  </span>
                  <ChevronRight />
                </button>
              ))}
              {!alerts.length && (
                <p className="empty">
                  {!report
                    ? "检查记录读取失败"
                    : report.gaps.length
                      ? "目录存在章号缺口，请核对。"
                      : latest
                        ? "目前未发现结构预警。"
                        : "写下正文后再核对。"}
                </p>
              )}
            </div>
          </section>
        </div>
        <div className="stack">
          <section className="sheet">
            <div className="heading">
              <h2>人物近况</h2>
              <button className="brown" onClick={() => nav("/persons/" + id)}>
                全部 {persons.length} 人<ChevronRight />
              </button>
            </div>
            <div className="rows people">
              {cast.slice(0, 4).map((p) => {
                const recent = book.rows.find((r) => r.number === p.last_chapter)
                const timeline = recent ? narrativeEvents(recent, book.hidden).reverse() : []
                const event =
                  timeline.find((e) => e.actor === p.name) ??
                  timeline.find((e) => e.participants?.includes(p.name))
                return (
                  <button
                    className="rowlink"
                    key={p.name}
                    onClick={() => nav("/persons/" + id + "?person=" + encodeURIComponent(p.name))}
                  >
                    <span className="avatar">{p.name.slice(0, 1)}</span>
                    <span className="grow">
                      <span className="meta">
                        <b>{p.name}</b>
                        <em>{p.last_chapter > 0 ? "第 " + p.last_chapter + " 章" : "设定人物"}</em>
                      </span>
                      <small className="short-copy">{event?.summary || p.description || "暂无近况记录"}</small>
                    </span>
                    <ChevronRight />
                  </button>
                )
              })}
              {!cast.length && <p className="empty">暂无人物记录</p>}
            </div>
          </section>
          <section className="sheet">
            <div className="heading">
              <h2>待回收伏笔</h2>
              <button className="brown" onClick={() => nav("/foreshadowing/" + id)}>
                查看全部
                <ChevronRight />
              </button>
            </div>
            <div className="rows">
              {pending.slice(0, 4).map((t) => (
                <button key={t.key} className="rowlink" onClick={() => nav(threadPath(id, t))}>
                  <span className="grow">{t.name}</span>
                  <small>第 {t.first_chapter} 章埋设</small>
                  <ChevronRight />
                </button>
              ))}
              {!pending.length && <p className="empty">暂无待回收记录</p>}
            </div>
          </section>
        </div>
      </div>
      {check !== null && (
        <HealthReportModal
          initialFinding={check}
          open
          storyTitle={title}
          storyId={Number(id)}
          onClose={() => setCheck(null)}
        />
      )}
    </div>
  )
}
