import { useEffect, useState, type CSSProperties } from "react"
import { useNavigate, useParams, useSearchParams } from "react-router-dom"
import { ChevronRight, Feather, History, Network, Package, Search, Users } from "lucide-react"
import { fetchPersons, fetchEntityProfile, type PersonSummary } from "../api/client"
import type { PersonProfile } from "../api/types"
import { searchChapters, type ChapterSearchResult } from "../../lib/api/chapters"
import { BookReader, ReadButton } from "../components/world/BookReader"
import { EntityCardDrawer } from "../components/entity-cards/EntityCardDrawer"
import { useEntityCardStore } from "../stores/entityCardStore"
import { useVisualizationFocusStore } from "../stores/visualizationFocusStore"
import "../components/world/world-book.css"

const hues = [
  ["#506f61", "#e3ece5"],
  ["#865131", "#efe1d1"],
  ["#535c73", "#e5e8ed"],
  ["#75604f", "#ebe4d9"],
  ["#906335", "#f2e6d4"],
]
function tone(index: number) {
  const [ink, fill] = hues[Math.max(0, index) % hues.length]
  return { "--tone": ink, "--tint": fill } as CSSProperties
}
function PersonQuotes({ id, name }: { id: string; name: string }) {
  const [data, setData] = useState<ChapterSearchResult[] | null>()
  useEffect(() => {
    let live = true
    searchChapters(Number(id), name)
      .then((r) => {
        if (live) setData(r.results)
      })
      .catch(() => {
        if (live) setData(null)
      })
    return () => {
      live = false
    }
  }, [id, name])
  if (!data) return <p className="empty">{data === null ? "原文检索失败。" : "正在检索原文…"}</p>
  return (
    <>
      <small>仅检索“{name}”，提及姓名不一定表示实际出场。</small>
      {data.length === 0 && <p className="empty">未找到同名原文。</p>}
      {data
        .slice()
        .sort((a, b) => b.chapter_number - a.chapter_number)
        .map((c, i) => (
          <details key={c.id} open={i === 0}>
            <summary>
              第 {c.chapter_number} 章 {c.title} · {c.hit_count} 处
            </summary>
            {c.snippets.map((s, j) => (
              <p className="quote text" key={j}>
                {s.split(name).map((part, k) => (
                  <span key={k}>
                    {k > 0 && <mark>{name}</mark>}
                    {part}
                  </span>
                ))}
              </p>
            ))}
            <ReadButton id={id} n={c.chapter_number} phrase={name} />
          </details>
        ))}
    </>
  )
}
function PersonDetail({
  id,
  summary,
  persons,
  select,
}: {
  id: string
  summary: PersonSummary
  persons: PersonSummary[]
  select: (s: string) => void
}) {
  const [data, load] = useState<PersonProfile | null>()
  const [params, setParams] = useSearchParams()
  const sections = ["overview", "history", "relations", "items", "quotes", "appearance"]
  const section = Math.max(0, sections.indexOf(params.get("section") ?? "overview"))
  const show = (index: number) => setParams({ person: summary.name, section: sections[index] }, { replace: true })
  const [reading, read] = useState<number>()
  const open = useEntityCardStore((s) => s.openCard)
  const nav = useNavigate()
  const name = summary.name
  useEffect(() => {
    let live = true
    fetchEntityProfile(id, name, "person")
      .then((r) => {
        if (live) load(r as unknown as PersonProfile)
      })
      .catch(() => {
        if (live) load(null)
      })
    return () => {
      live = false
    }
  }, [id, name])
  const appearances = data?.appearances ?? []
  const looks = appearances
    .filter((a) => a.chapters.some((n) => n > 0))
    .slice()
    .sort((a, b) => Math.max(...b.chapters) - Math.max(...a.chapters))
  const latest = looks[0]
  const traits = appearances.filter((a) => a.chapters.includes(0))
  const experience = (data?.experiences ?? []).filter((x) => x.chapter > 0)
  const chapters = [...new Set(experience.map((x) => x.chapter))].sort((a, b) => b - a)
  const relations = data?.relations ?? []
  const inventory = data?.items ?? []
  const items = [...new Set(inventory.map((i) => i.item_name))]
  const labels = [
    "概览",
    "经历 " + experience.length,
    "关系 " + relations.length,
    "物品 " + items.length,
    "原文证据",
    "外貌变化",
  ]
  const graph = () => nav("/graph/" + id + "?focus=" + encodeURIComponent(name))
  const trail = (limit?: number) =>
    chapters.length ? (
      chapters.slice(0, limit).map((n) => (
        <div className="flow" key={n}>
          <span>第 {n} 章</span>
          <div>
            {experience
              .filter((x) => x.chapter === n)
              .map((x, k) => (
                <button key={k} className="evt" onClick={() => read(n)}>
                  <span>{x.summary}</span>
                  <small>{x.location}</small>
                </button>
              ))}
          </div>
        </div>
      ))
    ) : (
      <p className="note">暂未记录正文经历。</p>
    )
  const kin = relations.length ? (
    relations.map((r, i) => {
      const idx = persons.findIndex((v) => v.name === r.other_person)
      return (
        <div key={i}>
          <button
            className="kin"
            onClick={() => (idx < 0 ? open(r.other_person, "person") : select(r.other_person))}
          >
            <span className="avatar" style={tone(idx)}>
              {r.other_person.slice(0, 1)}
            </span>
            <span className="grow">
              <b>{r.other_person}</b>
              <small className="tag dim">{r.stages.at(-1)?.relation_type}</small>
            </span>
            <ChevronRight />
          </button>
          {section === 2 &&
            r.stages.map((s, j) => (
              <div className="lined" key={j}>
                <b>
                  {s.relation_type} ·{" "}
                  {s.chapters.some((n) => n > 0)
                    ? "第 " + s.chapters.filter((n) => n > 0).join("、") + " 章"
                    : "设定关系"}
                </b>
                <p>{s.evidences?.join(" / ") || s.evidence}</p>
              </div>
            ))}
        </div>
      )
    })
  ) : (
    <p className="note">暂无关系记录。</p>
  )
  const objects = items.length ? (
    items.map((item) => (
      <button key={item} className="artifact" onClick={() => open(item, "item")}>
        <Package />
        <b className="grow">{item}</b>
        <small>{inventory.filter((x) => x.item_name === item).length} 条记录</small>
        <ChevronRight />
      </button>
    ))
  ) : (
    <p className="note">尚无关联物品。</p>
  )
  return (
    <div className="pbody">
      <div className="hero-person">
        <div className="seal" style={tone(persons.indexOf(summary))}>
          {name.slice(0, 1)}
        </div>
        <div>
          <h1>
            {name}
            {!!summary.aliases?.length && <span>别名 {summary.aliases.join("、")}</span>}
          </h1>
          <div className="byline">
            {summary.first_chapter > 0 ? (
              <>
                <span>
                  首现 <b>第 {summary.first_chapter} 章</b>
                </span>
                <span>
                  最近 <b>第 {summary.last_chapter} 章</b>
                </span>
                <span>
                  出场 <b>{summary.chapter_count} 章</b>
                </span>
              </>
            ) : (
              <span>设定人物</span>
            )}
          </div>
        </div>
      </div>
      <div className="pnav">
        {labels.map((label, i) => (
          <button key={i} className={section === i ? "active" : ""} onClick={() => show(i)}>
            {label}
          </button>
        ))}
      </div>
      {data === undefined ? (
        <p className="empty">加载人物经历…</p>
      ) : section === 4 ? (
        <div className="pdetail">
          <PersonQuotes id={id} name={name} />
        </div>
      ) : !data ? (
        <p role="alert" className="empty">
          暂时无法读取这位人物的记录。
        </p>
      ) : section === 0 ? (
        <div className="pgrid">
          <section>
            <div className="modtitle">
              <h3>
                <Feather />
                当前状态
              </h3>
              <button onClick={() => show(4)}>
                查看原文
                <ChevronRight />
              </button>
            </div>
            <p className="person-summary">
              {experience
                .filter((e) => e.chapter === chapters[0])
                .slice(-2)
                .map((e) => e.summary)
                .join("；") ||
                summary.description ||
                "暂无正文记录"}
            </p>
            {latest && (
              <button className="quot" onClick={() => read(Math.max(...latest.chapters))}>
                {latest.description}
                <small>出场写照 · 第 {Math.max(...latest.chapters)} 章</small>
              </button>
            )}
            {!!traits.length && (
              <details>
                <summary>人物设定</summary>
                {traits.map((t, i) => (
                  <p key={i}>{t.description}</p>
                ))}
              </details>
            )}
            <hr className="sep" />
            <div className="modtitle">
              <h3>
                <History />
                近期经历
              </h3>
              <button onClick={() => show(1)}>
                全部 {experience.length} 条<ChevronRight />
              </button>
            </div>
            {trail(2)}
          </section>
          <aside>
            <div className="modtitle">
              <h3>
                <Users />
                关键关系
              </h3>
              <button onClick={graph}>
                关系图
                <ChevronRight />
              </button>
            </div>
            {kin}
            <hr className="sep" />
            <div className="modtitle">
              <h3>
                <Package />
                关联物品
              </h3>
              <small>{items.length} 件</small>
            </div>
            {objects}
          </aside>
        </div>
      ) : (
        <div className="pdetail">
          {section === 1 ? (
            trail()
          ) : section === 2 ? (
            kin
          ) : section === 3 ? (
            objects
          ) : looks.length ? (
            looks.map((a, i) => (
              <div className="lined" key={i}>
                <b>第 {a.chapters.filter((n) => n > 0).join("、")} 章</b>
                <p>{a.description}</p>
              </div>
            ))
          ) : (
            <p>暂无外貌记录。</p>
          )}
        </div>
      )}
      {reading && <BookReader id={id} n={reading} onClose={() => read(undefined)} />}
    </div>
  )
}

export default function PersonHubPage() {
  const { novelId: id = "" } = useParams()
  const [params, setParams] = useSearchParams()
  const nav = useNavigate()
  const focus = useVisualizationFocusStore((s) => s.focusPerson)
  const clearFocus = useVisualizationFocusStore((s) => s.setFocusPerson)
  const [persons, setPersons] = useState<PersonSummary[]>([])
  const [search, setSearch] = useState("")
  const [state, setState] = useState("正在读取人物名册…")
  const open = useEntityCardStore((s) => s.openCard)
  const close = useEntityCardStore((s) => s.close)
  useEffect(() => {
    let live = true
    close()
    setState("正在读取人物名册…")
    setPersons([])
    fetchPersons(id)
      .then((r) => {
        if (live) {
          setPersons(r.persons)
          setState("")
        }
      })
      .catch(() => {
        if (live) setState("读取人物失败。")
      })
    return () => {
      live = false
      close()
    }
  }, [id, close])
  useEffect(() => {
    if (focus && !params.get("person")) {
      setParams({ person: focus }, { replace: true })
      clearFocus(null)
    }
  }, [focus, params, setParams, clearFocus])
  function select(name: string) {
    setSearch("")
    setParams({ person: name })
  }
  const rows = persons.filter((p) => [p.name, ...(p.aliases ?? [])].some((n) => n.includes(search.trim())))
  const current = rows.find((p) => p.name === params.get("person")) ?? rows[0]
  return (
    <div className="world-book">
      <div className="bar">
        <h1>人物档案</h1>
        {current && (
          <div className="actions">
            <button className="btn" onClick={() => open(current.name, "person")}>
              完整档案与别名
            </button>
            <button
              className="btn brown"
              onClick={() => nav("/graph/" + id + "?focus=" + encodeURIComponent(current.name))}
            >
              <Network />
              在关系图中查看
            </button>
          </div>
        )}
      </div>
      <div className="sheet cast">
        <aside className="roster">
          <h2>
            人物名册 <small>全书 {persons.length} 人</small>
          </h2>
          <label>
            <Search />
            <input
              type="search"
              value={search}
              aria-label="搜索人物"
              placeholder="搜索人物或别名"
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          {[true, false].map((written) => {
            const list = rows.filter((p) => p.first_chapter > 0 === written)
            return list.length ? (
              <section key={String(written)}>
                {!written && <small>记忆人物</small>}
                {list.map((p) => (
                  <button key={p.name} className={p === current ? "active" : ""} onClick={() => select(p.name)}>
                    <span className="avatar" style={tone(persons.indexOf(p))}>
                      {p.name.slice(0, 1)}
                    </span>
                    <span className="grow">
                      <b>{p.name}</b>
                      <small>{written ? "出场 " + p.chapter_count + " 章" : "设定人物"}</small>
                    </span>
                    <ChevronRight />
                  </button>
                ))}
              </section>
            ) : null
          })}
        </aside>
        {current ? (
          <PersonDetail key={id + current.name} id={id} persons={persons} select={select} summary={current} />
        ) : (
          <p className="empty">{state || (search ? "未找到匹配的人物" : "还没有人物记录。")}</p>
        )}
      </div>
      <EntityCardDrawer novelId={id} />
    </div>
  )
}
