import { useState, useEffect, type CSSProperties } from "react"
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom"
import { BookOpen, Check, ChevronLeft, ChevronRight, GitBranch, ListTree, Search } from "lucide-react"
import { fetchLocationConflicts, type TrailPoint } from "../api/client"
import { useBookIndex, pointLabel, isPaid, type BookIndex, type Thread } from "../lib/worldIndex"
import { BookNotice, ReadButton } from "../components/world/BookReader"
import { ChapterEvents } from "./ChapterEvents"

interface Track {
  key: string
  name: string
  status: string
  notes: string
  people: string[]
  points: TrailPoint[]
}
function originalPlan(book: BookIndex): Track[] {
  return book.seeds.map((s, i) => {
    const points: TrailPoint[] = []
    if (s.setup_chapter) points.push({ chapter: s.setup_chapter, kind: "planted", summary: "计划埋设", quote: "" })
    for (const ch of s.echo_chapters ?? [])
      if (ch > 0) points.push({ chapter: ch, kind: "advanced", summary: "计划呼应", quote: "" })
    if (s.payoff_chapter)
      points.push({ chapter: s.payoff_chapter, kind: "paid_off", summary: s.payoff || "计划回收", quote: "" })
    return {
      key: "plan:" + i,
      name: s.seed || "",
      status: "计划",
      notes: s.payoff || "",
      people: [],
      points: points.sort((a, b) => a.chapter - b.chapter),
    }
  })
}
function actual(f: Thread): Track {
  return {
    key: f.key,
    name: f.name,
    status: isPaid(f) ? "已回收" : f.status === "dropped" ? "已搁置" : "待回收",
    people: f.related ?? [],
    notes: (isPaid(f) && f.resolution ? f.resolution : f.content) || "",
    points: f.points,
  }
}
function Status({ row }: { row: Track }) {
  return (
    <span className={"tag " + (row.status === "已回收" ? "ok" : row.status === "待回收" ? "" : "dim")}>
      {row.status}
    </span>
  )
}
function pointTitle(p: TrailPoint, plan: boolean) {
  return (plan ? "计划" : "") + pointLabel[p.kind]
}
function glyph(p: TrailPoint, plan: boolean) {
  if (plan) return p.kind === "paid_off" ? "due" : p.kind === "planted" ? "planned" : "develop"
  return { planted: "start", advanced: "develop", paid_off: "paid", review: "review" }[p.kind]
}
function PointIcon({ shape }: { shape: string }) {
  return <i className={"glyph " + shape}>{shape === "paid" && <Check />}</i>
}

function Conflicts({ id, expanded }: { id: string; expanded: boolean }) {
  const [records, setRecords] = useState<Awaited<ReturnType<typeof fetchLocationConflicts>> | null>()
  useEffect(() => {
    let live = true
    fetchLocationConflicts(id)
      .then((v) => {
        if (live) setRecords(v)
      })
      .catch(() => {
        if (live) setRecords(null)
      })
    return () => {
      live = false
    }
  }, [id])
  const list = Object.entries(records ?? {}).flatMap(([location, items]) =>
    items.map((it) => ({ ...it, location })),
  )
  return (
    <details open={expanded} className="lined">
      <summary>地点冲突 · {records ? list.length + " 条" : records === null ? "读取失败" : "读取中"}</summary>
      {records && !list.length && <p className="sub">当前档案中没有地点冲突记录。</p>}
      {list.map((x, k) => (
        <div className="lined" key={k}>
          <b>
            {x.location} · {x.type} · {x.severity}
          </b>
          <p>{x.description}</p>
          <small>涉及第 {x.chapters.join("、")} 章</small>
        </div>
      ))}
    </details>
  )
}

const WINDOW = 10
export default function PlotHubPage() {
  const { novelId = "" } = useParams()
  const { book, retry } = useBookIndex(novelId)
  return (
    <div className="world-book">
      {book ? (
        <>
          <BookNotice book={book} retry={retry} />
          <PlotBook key={novelId} book={book} id={novelId} />
        </>
      ) : (
        <p className="empty">正在读取伏笔…</p>
      )}
    </div>
  )
}
function PlotBook({ book, id }: { book: BookIndex; id: string }) {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const loc = useLocation()
  const [filter, setFilter] = useState("全部")
  const [search, setSearch] = useState("")
  const [selection, select] = useState<{ key: string; index: number }>()
  const [offset, setOffset] = useState<number>()
  const detail = params.get("view") === "detail"
  const plan = !detail && filter === "原计划"
  const raw = book.threads.map(actual)
  const groups = ["全部", "待回收", "已回收", ...(raw.some((r) => r.status === "已搁置") ? ["已搁置"] : [])]
  const rows = plan
    ? originalPlan(book)
    : raw.filter(
        (t) =>
          (filter === "全部" || t.status === filter) &&
          [t.name, t.notes, ...t.people].join(" ").includes(search.trim()),
      )
  const selected = rows.find((t) => t.key === (selection?.key ?? params.get("clue"))) ?? rows[0]
  const steps = selected?.points ?? []
  const idx =
    selection?.key === selected?.key && selection
      ? selection.index
      : steps.findIndex((p) => p.chapter === Number(params.get("chapter")))
  const current = steps[idx] ?? steps.at(-1)
  const catalog = new Map(book.rows.map((r) => [r.number, r]))
  const chapters = [
    ...new Set([
      ...book.rows.filter((r) => plan || r.state === "written" || r.events.length).map((r) => r.number),
      ...(plan ? rows : raw).flatMap((r) => r.points.map((p) => p.chapter)),
    ]),
  ].sort((a, b) => a - b)
  const start = offset ?? Math.floor(Math.max(0, chapters.indexOf(current?.chapter)) / WINDOW) * WINDOW
  const slice = chapters.slice(start, start + WINDOW)
  const quoteCount = raw.reduce((n, r) => n + r.points.filter((p) => !!p.quote).length, 0)
  function choose(r: Track, i = r.points.length - 1) {
    select({ key: r.key, index: i })
    setOffset(undefined)
  }
  function changeFilter(f: string) {
    setSearch("")
    setFilter(f)
    setOffset(undefined)
    if (f !== "原计划" && f !== "全部") {
      const first = raw.find((r) => r.status === f)
      if (first && selected?.status !== f) choose(first)
    }
  }
  function changeView(next: boolean) {
    if (plan) changeFilter("全部")
    const query = new URLSearchParams()
    if (next) query.set("view", "detail")
    if (selected && !plan) {
      query.set("clue", selected.key)
      if (current) query.set("chapter", String(current.chapter))
    }
    setParams(query, { replace: true })
  }
  const filters = (
    <>
      {groups.map((k) => (
        <button
          key={k}
          aria-pressed={filter === k}
          className={filter === k ? "pick" : ""}
          onClick={() => changeFilter(k)}
        >
          {k} {raw.filter((t) => k === "全部" || t.status === k).length}
        </button>
      ))}
    </>
  )
  const openChapter = (n: number) => navigate("/chapmap/" + id + "?chapter=" + n)
  const chapterLink = current && (
    <button className="brown" onClick={() => openChapter(current.chapter)}>
      <ListTree />
      查看第 {current.chapter} 章大纲
      <ChevronRight />
    </button>
  )
  const evidence = current && (
    <div className="infoQuote">
      <div className="flex row">
        <b>
          第 {current.chapter} 章 {catalog.get(current.chapter)?.title}
        </b>
        <span className="tag">{pointTitle(current, plan)}</span>
      </div>
      {plan ? (
        <p>{current.summary} · 仅为规划，未计入已写进度。</p>
      ) : (
        <>
          {current.quote ? (
            <p>“{current.quote}”</p>
          ) : (
            <p className="note">这条记录没有可核对的逐字引文，需回看本章。</p>
          )}
        </>
      )}
      <div className="flex">
        {!plan && <ReadButton id={id} n={current.chapter} phrase={current.quote} />}
        {chapterLink}
      </div>
    </div>
  )
  const empty = (
    <div className="empty">
      {search || (rows.length === 0 && !plan && raw.length)
        ? "没有匹配的伏笔"
        : plan
          ? "暂无伏笔计划"
          : "暂无正文伏笔记录"}
      {!plan && raw.length > 0 && (
        <button className="btn" onClick={() => changeFilter("全部")}>
          清除筛选
        </button>
      )}
    </div>
  )
  return (
    <>
      <div className="bar">
        <div>
          <h1>剧情与伏笔</h1>
          <small>
            {plan
              ? "仅展示建书时的伏笔安排"
              : book.rows.filter((c) => c.state === "written").length +
                " 章正文 · " +
                raw.length +
                " 条线索 · " +
                quoteCount +
                " 处原文摘录"}
          </small>
        </div>
        <div className="tabs">
          <button className={detail ? "active" : ""} onClick={() => changeView(true)}>
            <BookOpen />
            线索对照
          </button>
          <button className={!detail ? "active" : ""} onClick={() => changeView(false)}>
            <GitBranch />
            伏笔分布
          </button>
        </div>
      </div>
      {params.get("events") === "open" && <ChapterEvents book={book} novelId={id} />}
      {loc.pathname.startsWith("/conflicts/") && <Conflicts id={id} expanded />}
      {detail ? (
        <section className="sheet vbook chart">
          <aside className="vside">
            <label className="finder">
              <Search />
              <input
                type="search"
                aria-label="搜伏笔或人物"
                placeholder="搜伏笔或人物"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value)
                  setOffset(undefined)
                }}
              />
            </label>
            <div className="fmodes">{filters}</div>
            <div className="flist">
              {rows.map((r) => (
                <button key={r.key} className={selected === r ? "pick" : ""} onClick={() => choose(r, 0)}>
                  <span className="flex row">
                    <Status row={r} />
                    <small>{r.points.length} 处记录</small>
                  </span>
                  <b>{r.name}</b>
                  <small>{r.people.join("、")}</small>
                </button>
              ))}
            </div>
          </aside>
          {!selected ? (
            empty
          ) : (
            <div className="vmain fview">
              <div className="ohero">
                <div className="flex">
                  <h2>{selected.name}</h2>
                  <Status row={selected} />
                </div>
                <div className="flex">
                  {selected.people.map((who) => (
                    <button
                      key={who}
                      className="whochip"
                      onClick={() => navigate("/persons/" + id + "?person=" + encodeURIComponent(who))}
                    >
                      {who}
                    </button>
                  ))}
                </div>
              </div>
              <div className="vpad">
                <p className="fdesc">{selected.notes}</p>
                <h3>
                  <GitBranch />
                  原文轨迹
                </h3>
                <div className="frail">
                  {steps.map((p, j) => (
                    <button key={j} className={p === current ? "chosen" : ""} onClick={() => choose(selected, j)}>
                      <small>第 {p.chapter} 章</small>
                      <i />
                      <b>{pointLabel[p.kind]}</b>
                    </button>
                  ))}
                </div>
                {current?.summary && current.summary !== selected.notes && (
                  <p className="note">{current.summary}</p>
                )}
                {evidence}
                <div className="vstep">
                  <button onClick={() => changeView(false)}>返回分布</button>
                  {steps.length > 1 && (
                    <button onClick={() => choose(selected, (steps.indexOf(current) + 1) % steps.length)}>
                      {current === steps.at(-1) ? "回到首处" : "下一处记录"}
                      <ChevronRight />
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}
        </section>
      ) : (
        <section className="sheet mplot">
          <div className="mtop">
            <div className="scopebtn">
              {filters}
              <button aria-pressed={plan} onClick={() => changeFilter("原计划")}>
                原计划 {book.seeds.length}
              </button>
            </div>
            <div className="keys">
              {(plan
                ? [
                    ["planned", "计划埋设"],
                    ["develop", "计划呼应"],
                    ["due", "计划回收"],
                  ]
                : [
                    ["start", "埋设"],
                    ["develop", "推进"],
                    ["review", "待核实"],
                    ["paid", "回收"],
                  ]
              ).map(([k, t]) => (
                <span key={k}>
                  <PointIcon shape={k} />
                  {t}
                </span>
              ))}
            </div>
            {chapters.length > WINDOW && (
              <div className="range-buttons">
                <button disabled={!start} onClick={() => setOffset(start - WINDOW)} aria-label="上一组章节">
                  <ChevronLeft />
                </button>
                <select aria-label="章节范围" value={start} onChange={(e) => setOffset(+e.target.value)}>
                  {chapters.map(
                    (n, i) =>
                      i % WINDOW === 0 && (
                        <option value={i} key={n}>
                          第 {n}–{chapters[Math.min(chapters.length - 1, i + WINDOW - 1)]} 章
                        </option>
                      ),
                  )}
                </select>
                <button
                  aria-label="下一组章节"
                  disabled={start + WINDOW >= chapters.length}
                  onClick={() => setOffset(start + WINDOW)}
                >
                  <ChevronRight />
                </button>
              </div>
            )}
          </div>
          {search && <button onClick={() => changeFilter("全部")}>搜索“{search}” · 清除</button>}
          {selected ? (
            <>
              <div className="mwrap">
                <div className="mgrid" style={{ "--count": Math.max(1, slice.length) } as CSSProperties}>
                  <div className="matrixline axis">
                    <span>{plan ? "计划线索" : "正文线索"}</span>
                    {slice.map((n) => (
                      <button key={n} onClick={() => openChapter(n)}>
                        <b>第 {n} 章</b>
                        <small>{catalog.get(n)?.title || ""}</small>
                      </button>
                    ))}
                  </div>
                  {rows.map((r) => {
                    const first = r.points[0]?.chapter,
                      last = r.points.at(-1)?.chapter ?? first
                    return (
                      <div
                        key={r.key}
                        className={[
                          "matrixline",
                          selected === r ? "selected" : "",
                          plan ? "plannedRow" : r.status === "已回收" ? "paidRow" : "",
                        ].join(" ")}
                      >
                        <button className="rowname" onClick={() => choose(r)}>
                          <span>{r.name}</span>
                          <Status row={r} />
                        </button>
                        {slice.map((n) => {
                          const hits = r.points.filter((p) => p.chapter === n)
                          return (
                            <div className="square" key={n}>
                              {first !== last && n >= first && n <= last && (
                                <i className={"wire " + (n === first ? "first" : n === last ? "last" : "")} />
                              )}
                              {hits.map((p, j) => (
                                <button
                                  key={j}
                                  title={p.summary || pointTitle(p, plan)}
                                  className="tick"
                                  onClick={() => choose(r, r.points.indexOf(p))}
                                  aria-label={r.name + " · 第 " + n + " 章 · " + pointTitle(p, plan)}
                                  aria-pressed={current === p}
                                >
                                  <PointIcon shape={glyph(p, plan)} />
                                </button>
                              ))}
                            </div>
                          )
                        })}
                      </div>
                    )
                  })}
                </div>
              </div>
              <section className="explain">
                <div className="infoCopy">
                  <div className="infotop">
                    <h2>{selected.name}</h2>
                    <Status row={selected} />
                  </div>
                  <p>{selected.notes || "未填写说明"}</p>
                  {!plan && (
                    <button className="brown" onClick={() => changeView(true)}>
                      查看整条线索
                      <ChevronRight />
                    </button>
                  )}
                </div>
                {evidence ?? <p className="note">尚未指定章节。</p>}
              </section>
            </>
          ) : (
            empty
          )}
        </section>
      )}
      {params.get("events") !== "open" && <ChapterEvents book={book} novelId={id} />}
      {!loc.pathname.startsWith("/conflicts/") && <Conflicts id={id} expanded={false} />}
    </>
  )
}
