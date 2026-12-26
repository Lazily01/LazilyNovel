import { useEffect, useState, useRef } from "react"
import { useParams, useSearchParams } from "react-router-dom"
import {
  Search,
  LayoutGrid,
  Rows3,
  BookOpen,
  BookMarked,
  ChevronRight,
  MapPin,
  Package,
  Building2,
  ScrollText,
  Users,
  Library,
  Network,
  History,
  ArrowUpDown,
  ListTree,
  Tags,
  ArrowUpRight,
  X,
  FileText,
  Store,
  Warehouse,
  Mountain,
  Landmark,
  Milestone,
  ArrowRight,
} from "lucide-react"
import { useEntityCardStore } from "../stores/entityCardStore"
import { EntityCardDrawer } from "../components/entity-cards/EntityCardDrawer"
import { MyEditsPanel } from "../components/shared/MyEditsPanel"
import {
  fetchEncyclopediaEntries,
  fetchPersons,
  fetchEntityProfile,
  fetchConceptDetail,
  fetchMapData,
  listEntityOverrides,
  deleteEntityOverride,
} from "../api/client"
import type { EntityOverride, EntityType, MapData } from "../api/types"
import { BookReader } from "../components/world/BookReader"
import "../components/world/encyclopedia.css"
const categories = {
  all: ["全部", Library],
  person: ["人物", Users],
  location: ["地点", MapPin],
  item: ["物品", Package],
  org: ["组织", Building2],
  concept: ["概念", ScrollText],
} as const
type Entry = Awaited<ReturnType<typeof fetchEncyclopediaEntries>>["entries"][number] & {
  type: EntityType
  last_chapter: number
  chapter_count: number
  label: string
  desc: string
  query: string
  kind: string
}
type ProfileEvent = {
  chapter: number
  summary?: string
  description?: string
  text?: string
  actor?: string
  member?: string
  recipient?: string
  location?: string
}
interface Profile {
  experiences?: ProfileEvent[]
  events?: ProfileEvent[]
  member_events?: ProfileEvent[]
  flow?: ProfileEvent[]
  descriptions?: ProfileEvent[]
  excerpts?: ProfileEvent[]
  visitors?: { name: string; chapters: number[] }[]
  relations?: { other_person: string }[]
  related_entities?: { name: string }[]
  related_concepts?: string[]
  items?: { item_name: string }[]
  related_items?: string[]
}
type Target = Pick<Entry, "name" | "type">
type Open = (row: Target) => void
function useProfile(id: string, e?: Target) {
  const [result, set] = useState<{ key: string; data: Profile | null }>()
  const name = e?.name,
    type = e?.type,
    key = JSON.stringify([id, type, name])
  useEffect(() => {
    if (!name || !type) return
    let live = true
    const job = type === "concept" ? fetchConceptDetail(id, name) : fetchEntityProfile(id, name, type)
    Promise.resolve(job)
      .then((data) => {
        if (live) set({ key, data: data ?? null })
      })
      .catch(() => {
        if (live) set({ key, data: null })
      })
    return () => {
      live = false
    }
  }, [id, key, name, type])
  return result?.key === key ? result.data : undefined
}
const ident = (e: Target) => e.type + ":" + e.name
const nameOf = (e: { name: string }) => e.name
function Sigil({ row }: { row: Entry }) {
  const Icon = categories[row.type][1]
  return <span className={"sigil " + row.type}>{row.type === "person" ? row.name.slice(-1) : <Icon />}</span>
}
function InlineDetails({
  id,
  e,
  open,
  related,
  all,
  chapter,
}: {
  id: string
  e: Entry
  open: Open
  related: (e: Entry) => void
  all: Entry[]
  chapter: (n: number) => void
}) {
  const profile = useProfile(id, e)
  const p = profile ?? {}
  const lookup = (name: string | undefined) => {
    const hits = all.filter((r) => r.name === name)
    return hits.length === 1 ? hits[0] : undefined
  }
  const list = p.flow || p.experiences || p.events || p.member_events || p.excerpts || p.descriptions || []
  const recent = list
    .filter((v) => v.chapter > 0)
    .reverse()
    .slice(0, 3)
  const links = [
    ...new Set([
      ...(p.visitors || []).map(nameOf),
      ...(p.relations || []).map((r) => r.other_person),
      ...(p.related_entities || []).map(nameOf),
      ...(p.related_concepts || []),
      ...list.flatMap((r) => [r.actor, r.recipient, r.member, r.location]),
      ...(p.items || []).map((r) => r.item_name),
      ...(p.related_items || []),
    ]),
  ]
    .map(lookup)
    .filter((x): x is Entry => !!x && ident(x) !== ident(e))
    .slice(0, 6)
  return (
    <aside className="peek">
      <div className="art">
        <div className="peek-title">
          <Sigil row={e} />
          <div>
            <h2>{e.name}</h2>
            <span>
              {e.label}
              {e.kind ? " · " + e.kind : ""}
            </span>
          </div>
        </div>
      </div>
      <div className="summary">
        {e.first_chapter > 0 ? (
          <div className="numbers">
            <span>
              首现 <b>第 {e.first_chapter} 章</b>
            </span>
            <span>
              最近 <b>第 {e.last_chapter} 章</b>
            </span>
            <span>
              共 <b>{e.chapter_count} 章</b>
            </span>
          </div>
        ) : (
          <p className="peek-note">设定条目 · 暂无正文记录</p>
        )}
        <p>{e.desc || "尚无条目描述"}</p>
        {recent.length > 0 && e.type === "item" && (
          <button className="verify" onClick={() => chapter(recent[0].chapter)}>
            <BookMarked />
            核对第 {recent[0].chapter} 章物品原文
            <ChevronRight />
          </button>
        )}
        {profile === undefined ? (
          <small>正在读取记录…</small>
        ) : profile === null ? (
          <small>暂时无法读取关联记录。</small>
        ) : null}
        {!!recent.length && (
          <section>
            <h3>
              <History />
              {
                {
                  item: "物品流转记录",
                  person: "人物经历",
                  org: "成员变动",
                  location: "地点事件",
                  concept: "规则记录",
                }[e.type]
              }
              <small>{list.length} 条记录</small>
            </h3>
            {recent.map((v, i) => (
              <button key={i} className="event" onClick={() => chapter(v.chapter)}>
                <span>第 {v.chapter} 章</span>
                <span>{v.summary || v.description || v.text}</span>
                <ChevronRight />
              </button>
            ))}
          </section>
        )}
        {links.length > 0 && (
          <section>
            <h3>
              <Network />
              关联词条
            </h3>
            <div className="tags">
              {links.map((row) => (
                <button key={ident(row)} onClick={() => related(row)}>
                  {row.name}
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
      <div className="open">
        <button onClick={() => open(e)}>
          <FileText />
          查看完整档案
          <ArrowUpRight />
        </button>
      </div>
    </aside>
  )
}
const locationIcons: Record<string, typeof MapPin> = {
  店铺: Store,
  山: Mountain,
  库房: Warehouse,
  庙宇: Landmark,
  巷子: Milestone,
}
function Places({
  id,
  open,
  chapter,
  total,
}: {
  id: string
  open: Open
  chapter: (n: number) => void
  total: number
}) {
  const [start, setStart] = useState(1),
    [end, setEnd] = useState(total),
    [kind, pickKind] = useState(""),
    [text, search] = useState(""),
    [name, pick] = useState(""),
    [events, setEvents] = useState(false)
  const [snapshot, setSnapshot] = useState<MapData | null>()
  useEffect(() => {
    let live = true
    setSnapshot(undefined)
    fetchMapData(id, start, end)
      .then((value) => {
        if (live) setSnapshot(value)
      })
      .catch(() => {
        if (live) setSnapshot(null)
      })
    return () => {
      live = false
    }
  }, [id, start, end])
  const places = snapshot?.locations ?? []
  const inRange = (n: number) => n >= start && n <= end
  const available = places
    .filter((l) => (!kind || l.type === kind) && l.name.includes(text.trim()))
    .sort((a, b) => b.mention_count - a.mention_count)
  const current = available.find((l) => l.name === name) || available[0]
  const e: Target | undefined = current ? { name: current.name, type: "location" } : undefined
  const profile = useProfile(id, e)
  const p = profile ?? {}
  const data = snapshot
  const visitors = (p?.visitors || []).filter((v) => v.chapters.some(inRange))
  const descriptions = (p?.descriptions || []).filter((d) => inRange(d.chapter))
  const history = (p?.events || []).filter((d) => inRange(d.chapter))
  const ties = (data?.geography_context ?? [])
    .filter((d) => inRange(d.chapter))
    .flatMap((x) =>
      x.entries
        .filter((a) => a.type === "spatial" && a.name.split(" → ").includes(current?.name))
        .map((a) => ({ ...a, chapter: x.chapter })),
    )
  const span = (a: number, b: number) => (a === b ? "第 " + a + " 章" : "第 " + a + "–" + b + " 章")
  const range = (n: number, from: boolean) => (
    <select
      aria-label={from ? "起始章节" : "结束章节"}
      value={n}
      onChange={(ev) => {
        const v = +ev.target.value
        if (from) {
          setStart(v)
          setEnd(Math.max(end, v))
        } else {
          setEnd(v)
          setStart(Math.min(start, v))
        }
      }}
    >
      {Array.from({ length: total }, (_, i) => i + 1).map((x) => (
        <option key={x} value={x}>
          第 {x} 章
        </option>
      ))}
    </select>
  )
  const go = (n: string) => {
    pick(n)
    setEvents(false)
  }
  return (
    <div className="atlas">
      <div className="place-tools">
        <div className="pick-range">
          <BookOpen />
          {range(start, true)}
          <span>至</span>
          {range(end, false)}
        </div>
        <label className="find">
          <Search />
          <input
            value={text}
            placeholder="搜索地点"
            aria-label="搜索地点"
            onChange={(ev) => {
              search(ev.target.value)
            }}
          />
          {text && (
            <button onClick={() => search("")} aria-label="清空搜索">
              <X />
            </button>
          )}
        </label>
      </div>
      <div className="places">
        <aside className="place-list">
          <div className="place-line">
            <h2>
              地点目录 <small>{available.length} 处</small>
            </h2>
            <select
              aria-label="地点类型"
              value={kind}
              onChange={(ev) => {
                pickKind(ev.target.value)
              }}
            >
              <option value="">全部类型</option>
              {[...new Set(places.map((l) => l.type))].map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </div>
          <div className="place-scroll">
            {available.map((l) => {
              const Icon = locationIcons[l.type] || MapPin
              return (
                <button key={l.name} aria-pressed={current === l} onClick={() => go(l.name)}>
                  <span className="sigil location">
                    <Icon />
                  </span>
                  <span>
                    <strong>{l.name}</strong>
                    <small>
                      {l.type}
                      {l.parent ? " · " + l.parent : ""}
                    </small>
                  </span>
                  <small>{l.mention_count} 次</small>
                  <ChevronRight />
                </button>
              )
            })}
            {!data && <p className="zero">{data === null ? "地点读取失败，请切换章节重试。" : "正在读取…"}</p>}
            {data && !e && (
              <div className="zero">
                当前范围没有匹配地点
                <button
                  onClick={() => {
                    pickKind("")
                    search("")
                    setStart(1)
                    setEnd(total)
                  }}
                >
                  重置筛选
                </button>
              </div>
            )}
          </div>
        </aside>
        {e && current ? (
          <section className="place-detail" key={current.name}>
            <div className="place-banner">
              <h2>
                {current.name}
                <span>{current.type}</span>
              </h2>
              <div className="place-meta">
                提及 {current.mention_count} 次 ·{" "}
                {descriptions.length
                  ? span(descriptions[0].chapter, descriptions[descriptions.length - 1].chapter)
                  : span(start, end)}
              </div>
              <button className="place-open" onClick={() => open(e)}>
                <FileText />
                打开档案
                <ArrowUpRight />
              </button>
            </div>
            <div className="place-content">
              <div className="time-col">
                <div className="view-buttons">
                  <button aria-pressed={!events} onClick={() => setEvents(false)}>
                    地点描写 <small>{descriptions.length}</small>
                  </button>
                  <button aria-pressed={events} onClick={() => setEvents(true)}>
                    相关事件 <small>{history.length}</small>
                  </button>
                </div>
                {(events ? history : descriptions).map((v, i) => (
                  <button key={i} className="moment" onClick={() => chapter(v.chapter)}>
                    <small>第 {v.chapter} 章</small>
                    <span>{v.summary || v.description}</span>
                    <ChevronRight />
                  </button>
                ))}
                {!(events ? history : descriptions).length && (
                  <p>{profile === null ? "读取失败" : profile ? "此范围内暂无记录。" : "正在读取…"}</p>
                )}
              </div>
              <div className="tie-col">
                <h3>
                  <Users />
                  到访人物
                </h3>
                <div className="tags">
                  {visitors.map((v) => (
                    <button key={v.name} onClick={() => open({ name: v.name, type: "person" })}>
                      {v.name}
                    </button>
                  ))}
                  {!visitors.length && <p>暂无到访记录</p>}
                </div>
                <h3>
                  <Milestone />
                  空间联系
                </h3>
                {ties.map((t, i) => (
                  <div className="tie" key={i}>
                    <div>
                      {t.name.split(" → ").map((n, j) => (
                        <span key={n}>
                          {j > 0 && <ArrowRight />}
                          {n !== current.name && places.some((l) => l.name === n) ? (
                            <button
                              onClick={() => {
                                pickKind("")
                                search("")
                                go(n)
                              }}
                            >
                              {n}
                            </button>
                          ) : (
                            n
                          )}
                        </span>
                      ))}
                    </div>
                    <button onClick={() => chapter(t.chapter)}>
                      {t.text} <small>第 {t.chapter} 章</small>
                    </button>
                  </div>
                ))}
                {!ties.length && <p>本范围暂无相邻地点的记录。</p>}
              </div>
            </div>
          </section>
        ) : (
          <div className="place-detail zero">选择地点查看它的故事</div>
        )}
      </div>
    </div>
  )
}
export default function EncyclopediaPage({ initialView = "all" }: { initialView?: "all" | "locations" }) {
  const { novelId = "" } = useParams()
  return <Encyclopedia key={novelId} id={novelId} initialView={initialView} />
}
function Encyclopedia({ id, initialView }: { id: string; initialView: string }) {
  const [params, setParams] = useSearchParams()
  const mode = params.get("section") || (initialView === "locations" ? "tree" : "index")
  const [current, choose] = useState(""),
    [category, setCategory] = useState("all"),
    [q, query] = useState(""),
    [sort, order] = useState("count"),
    [cards, layout] = useState(false),
    [kind, setKind] = useState("")
  const openCard = useEntityCardStore((s) => s.openCard)
  const closeCard = useEntityCardStore((s) => s.close)
  const [all, update] = useState<Entry[]>([])
  const [state, setState] = useState("正在读取百科…")
  const [overrides, saveEdits] = useState<EntityOverride[]>([])
  const [failed, fail] = useState(false)
  const [revision, reload] = useState(0)
  const [total, setTotal] = useState(0)
  const [reading, chapter] = useState<number>()
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let live = true
    Promise.allSettled([fetchEncyclopediaEntries(id), listEntityOverrides(id), fetchPersons(id)]).then(
      ([data, edits, people]) => {
        if (!live) return
        const roster = people.status === "fulfilled" ? (people.value?.persons ?? []) : []
        const aliases = new Map(roster.map((p) => [p.name, p.aliases ?? []]))
        setTotal(people.status === "fulfilled" ? (people.value?.total_chapters ?? 0) : 0)
        if (data.status === "fulfilled") {
          update(
            data.value.entries.map((entry) => {
              const type = entry.type as EntityType
              const label = categories[type]?.[0] || "概念"
              const desc = entry.definition || ""
              const kind =
                entry.category && entry.category !== entry.type
                  ? entry.category
                  : type === "location" && entry.tier
                    ? entry.tier
                    : type === "item" && desc.includes(" - ")
                      ? desc.split(" - ")[0]
                      : ""
              return {
                ...entry,
                type: categories[type] ? type : ("concept" as const),
                kind,
                label,
                desc,
                query: [entry.name, desc, label, kind, ...(aliases.get(entry.name) ?? [])].join(" ").toLowerCase(),
                last_chapter: entry.last_chapter ?? entry.first_chapter,
                chapter_count: entry.chapter_count ?? 0,
              }
            }),
          )
          setState("")
        } else setState("百科读取失败")
        fail(edits.status === "rejected")
        if (edits.status === "fulfilled") saveEdits(edits.value.overrides)
      },
    )
    return () => {
      live = false
      closeCard()
    }
  }, [id, revision, closeCard])
  function switchView(k: string) {
    setParams({ section: k })
    closeCard()
  }
  function reset() {
    query("")
    setCategory("all")
    setKind("")
  }
  function select(row: Entry) {
    choose(ident(row))
  }
  function scroll() {
    if (list.current) list.current.scrollTop = 0
  }
  function related(row: Entry) {
    reset()
    select(row)
    requestAnimationFrame(() =>
      list.current?.querySelector("[aria-pressed=true]")?.scrollIntoView({ block: "nearest" }),
    )
  }
  const counted = all.filter((e) => e.query.includes(q.trim().toLowerCase()) && (!kind || kind === e.kind))
  const entries = counted
    .filter((e) => category === "all" || category === e.type)
    .sort((a, b) => {
      if (sort === "name") return a.name.localeCompare(b.name, "zh-CN")
      if (sort === "recent") return b.last_chapter - a.last_chapter || b.chapter_count - a.chapter_count
      if (sort === "first") return a.first_chapter - b.first_chapter
      return b.chapter_count - a.chapter_count
    })
  const e = entries.find((r) => ident(r) === current) || entries[0]
  const open: Open = (r) => openCard(r.name, r.type)
  if (state)
    return (
      <div className="book-notice">
        {state}
        {state.includes("失败") && <button onClick={() => reload((n) => n + 1)}>重试</button>}
      </div>
    )
  return (
    <div className="lex">
      <div className="lexhead">
        <div className="caption">
          <h1>世界百科</h1>
          <small>全书 {all.length} 个词条</small>
        </div>
        <div className="links">
          {(
            [
              ["index", "词条索引", BookMarked],
              ["tree", "地点层级", ListTree],
              ["edits", "我的修正", History],
            ] as const
          ).map(([key, label, Icon]) => (
            <button key={key} aria-pressed={key === mode} onClick={() => switchView(key)}>
              <Icon />
              {label}
            </button>
          ))}
        </div>
      </div>
      {mode === "tree" ? (
        <Places
          id={id}
          chapter={chapter}
          total={Math.max(1, total, ...all.map((r) => r.last_chapter))}
          open={open}
        />
      ) : mode === "edits" ? (
        <div className="revisions">
          <MyEditsPanel
            overrides={overrides}
            loadFailed={failed}
            onUndo={async (key) => {
              await deleteEntityOverride(id, key)
              reload((n) => n + 1)
            }}
            onOpenEntity={(n) => {
              const hit = all.find((r) => r.name === n)
              if (hit) open(hit)
            }}
          />
        </div>
      ) : (
        <>
          <div className="lexgrid">
            <div className="registry">
              <div className="cats">
                {Object.entries(categories).map(([k, [label]]) => (
                  <button
                    key={k}
                    aria-pressed={category === k}
                    onClick={() => {
                      setCategory(k)
                      setKind("")
                      scroll()
                    }}
                  >
                    {label}
                    <span>{all.filter((x) => k === "all" || x.type === k).length}</span>
                  </button>
                ))}
              </div>
              <div className="utils">
                <label className="find">
                  <Search />
                  <input
                    aria-label="搜索百科"
                    placeholder="搜索词条、别名或描述"
                    value={q}
                    onChange={(ev) => {
                      query(ev.target.value)
                      scroll()
                    }}
                  />
                  {q && (
                    <button aria-label="清空搜索" onClick={() => query("")}>
                      <X />
                    </button>
                  )}
                </label>
                <label className="opt">
                  <Tags />
                  <select
                    aria-label="细类标签"
                    value={kind}
                    onChange={(ev) => {
                      setKind(ev.target.value)
                      scroll()
                    }}
                  >
                    <option value="">细类</option>
                    {[
                      ...new Set(
                        all
                          .filter((x) => category === "all" || x.type === category)
                          .map((r) => r.kind)
                          .filter(Boolean),
                      ),
                    ].map((k) => (
                      <option key={k}>{k}</option>
                    ))}
                  </select>
                </label>
                <label className="opt">
                  <ArrowUpDown />
                  <select
                    aria-label="排序"
                    value={sort}
                    onChange={(ev) => {
                      order(ev.target.value)
                      scroll()
                    }}
                  >
                    <option value="count">出场最多</option>
                    <option value="recent">最近出现</option>
                    <option value="first">首次出现</option>
                    <option value="name">名称排序</option>
                  </select>
                </label>
                <div className="switch">
                  <button
                    title="表格"
                    aria-label="表格"
                    aria-pressed={!cards}
                    onClick={() => {
                      layout(false)
                      scroll()
                    }}
                  >
                    <Rows3 />
                  </button>
                  <button
                    title="卡片"
                    aria-label="卡片"
                    aria-pressed={cards}
                    onClick={() => {
                      layout(true)
                      scroll()
                    }}
                  >
                    <LayoutGrid />
                  </button>
                </div>
              </div>
              {!cards && (
                <div className="tr th">
                  <span>词条</span>
                  <span>类别</span>
                  <span>简述</span>
                  <span>涉及章节</span>
                </div>
              )}
              <div ref={list} className={"scroll" + (cards ? " cards" : "")}>
                {entries.map((row) => (
                  <button
                    className={"tr result " + row.type}
                    key={ident(row)}
                    aria-pressed={row === e}
                    onClick={() => select(row)}
                  >
                    <span className="identity">
                      <Sigil row={row} />
                      <strong>{row.name}</strong>
                    </span>
                    <span className="category">{row.label}</span>
                    <span className="desc">
                      {parseDefinitionFields(row.desc).length
                        ? parseDefinitionFields(row.desc).map((v, i) => (
                            <span key={i}>
                              <b>{v.label}</b>：<span>{v.value}</span>{" "}
                            </span>
                          ))
                        : row.desc}
                    </span>
                    <span className="range">
                      {!row.first_chapter
                        ? "设定"
                        : row.first_chapter === row.last_chapter
                          ? "第 " + row.first_chapter + " 章"
                          : "第 " + row.first_chapter + "–" + row.last_chapter + " 章"}
                    </span>
                    <ChevronRight />
                  </button>
                ))}
                {!entries.length && (
                  <div className="zero">
                    <p>没有找到匹配的词条</p>
                    <button onClick={reset}>清除筛选</button>
                  </div>
                )}
              </div>
            </div>
            {e ? (
              <InlineDetails
                key={ident(e)}
                id={id}
                e={e}
                open={open}
                related={related}
                all={all}
                chapter={chapter}
              />
            ) : (
              <aside className="peek empty">请选择词条查看详情</aside>
            )}
          </div>
        </>
      )}
      <EntityCardDrawer novelId={id} />
      {reading && <BookReader id={id} n={reading} onClose={() => chapter(undefined)} />}
    </div>
  )
}

interface ParsedField {
  label: string
  value: string
}

function parseDefinitionFields(def: string): ParsedField[] {
  const clean = (def || "").trim()
  if (!clean) return []
  const parts = clean
    .split(/[；;\n]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (parts.length <= 1 && !clean.includes("：")) return []
  const fields: ParsedField[] = []
  for (const part of parts) {
    const idx = part.indexOf("：")
    if (idx > 0 && idx <= 10) {
      fields.push({ label: part.slice(0, idx).trim(), value: part.slice(idx + 1).trim() })
    }
  }
  return fields
}
