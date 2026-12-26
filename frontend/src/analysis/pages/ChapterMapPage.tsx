import { useEffect, useMemo, useState, useRef } from "react"
import { useParams, useNavigate, useSearchParams } from "react-router-dom"
import {
  NotebookText,
  Feather,
  ChevronLeft,
  ChevronRight,
  Clapperboard,
  Flag,
  Loader2,
  PenLine,
  GitBranch,
} from "lucide-react"
import { toast } from "sonner"
import { extractChapterScenesLLM, fetchChapterScenes } from "../api/client"
import type { Scene } from "../api/types"
import { SceneCard, SCENE_BORDER_COLORS } from "../components/shared/ScenePanel"
import AppModal from "../../components/shared/AppModal"
import { useBookIndex, pointLabel, threadPath, type BookChapter, similarChapter } from "../lib/worldIndex"
import { BookNotice, BookReader, ReadButton, useChapterText } from "../components/world/BookReader"
import { goWriteChapter } from "../lib/mainBridge"
import { usePlanningAssets } from "../lib/planningAssets"
import { useWorldActions } from "../app/WorldActionsContext"

interface ChapterBeat {
  lines: string[] // 核心事件/情绪/钩子等原始行
}

interface VolumeBeat {
  lines: string[]
}

const CN_NUM: Record<string, number> = {
  一: 1,
  二: 2,
  三: 3,
  四: 4,
  五: 5,
  六: 6,
  七: 7,
  八: 8,
  九: 9,
}

function cnToInt(s: string): number | null {
  if (/^\d+$/.test(s)) return Number(s)
  if (!s) return null
  if (s === "十") return 10
  if (s.length === 1) return CN_NUM[s] ?? null
  if (s.startsWith("十")) return 10 + (CN_NUM[s[1]] ?? 0)
  if (s.includes("十")) {
    const [tens, ones] = s.split("十")
    return (CN_NUM[tens] ?? 1) * 10 + (CN_NUM[ones] ?? 0)
  }
  return null
}

/** 解析节拍表文档：卷级节拍 + 章级节拍 */
function parseBeatsDoc(beats: string): { vols: Map<number, VolumeBeat>; chs: Map<number, ChapterBeat> } {
  const vols = new Map<number, VolumeBeat>()
  const chs = new Map<number, ChapterBeat>()
  if (!beats) return { vols, chs }
  const lines = beats.split("\n")
  let curVol: number | null = null
  let curCh: number | null = null
  for (const raw of lines) {
    const line = raw.trim()
    const vm = line.match(/^##\s*第\s*([一二三四五六七八九十\d]+)\s*卷/)
    if (vm) {
      const n = cnToInt(vm[1])
      if (n != null) {
        curVol = n
        curCh = null
        if (!vols.has(n)) vols.set(n, { lines: [] })
        continue
      }
    }
    const cm = line.match(/^##\s*第\s*(\d+)\s*章/)
    if (cm) {
      const n = Number(cm[1])
      curCh = n
      curVol = null
      if (!chs.has(n)) chs.set(n, { lines: [] })
      continue
    }
    if (line.startsWith("## ") || line.startsWith("# ")) {
      curVol = null
      curCh = null
      continue
    }
    if (!line || line.startsWith(">") || line.startsWith("|")) continue
    if (curCh != null && chs.has(curCh)) {
      if (line.startsWith("- ")) chs.get(curCh)!.lines.push(line.slice(2).trim())
    } else if (curVol != null && vols.has(curVol)) {
      if (line.startsWith("- ")) vols.get(curVol)!.lines.push(line.slice(2).trim())
    }
  }
  return { vols, chs }
}

function Excerpts({ id, n }: { id: string; n: number }) {
  const data = useChapterText(id, n)
  if (!data || data.error) return <p className="empty">{data?.error ? "暂时无法读取原文" : "正在读取正文…"}</p>
  const lines = data.text.split(/\n+/).filter((s) => s.trim())
  return (
    <>
      {[...new Set([0, Math.floor(lines.length / 2), lines.length - 1])].map(
        (i) =>
          lines[i] && (
            <section key={i}>
              <h3>{i === 0 ? "开头" : i === lines.length - 1 ? "结尾" : "中段"}</h3>
              <blockquote className="words">{lines[i]}</blockquote>
            </section>
          ),
      )}
    </>
  )
}

const stateNames = { written: "已写", draft: "疑似草稿", empty: "空章", planned: "仅计划" }
export default function ChapterMapPage() {
  const { novelId = "" } = useParams()
  const storyId = Number(novelId)
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const { lastChapter } = useWorldActions()
  const { book, retry } = useBookIndex(novelId)
  const { docs } = usePlanningAssets(novelId)
  const beats = useMemo(() => parseBeatsDoc(docs.beats ?? ""), [docs.beats])
  const [sceneView, setSceneView] = useState(false)
  const [reading, setReading] = useState<number>()
  const [sceneChapter, setSceneChapter] = useState<{ number: number; title: string } | null>(null)
  const [chapterScenes, setChapterScenes] = useState<Scene[]>([])
  const [sceneSource, setSceneSource] = useState<"llm" | "rule" | null>(null)
  const [scenesLoading, setScenesLoading] = useState(false)
  const [refiningScenes, setRefiningScenes] = useState(false)

  const generation = useRef(0)
  const openChapterScenes = (num: number, title: string) => {
    const requestId = ++generation.current
    setSceneChapter({ number: num, title })
    setChapterScenes([])
    setSceneSource(null)
    setScenesLoading(true)
    fetchChapterScenes(novelId ?? String(storyId), num)
      .then((res) => {
        if (requestId !== generation.current) return
        setChapterScenes(res.scenes ?? [])
        setSceneSource(res.source ?? "rule")
      })
      .catch(() => {
        if (requestId !== generation.current) return
        setChapterScenes([])
      })
      .finally(() => {
        if (requestId === generation.current) setScenesLoading(false)
      })
  }

  const refineChapterScenes = async () => {
    if (!sceneChapter || refiningScenes) return
    const requestId = ++generation.current
    setRefiningScenes(true)
    try {
      const res = await extractChapterScenesLLM(novelId ?? String(storyId), sceneChapter.number)
      if (generation.current !== requestId) return
      setChapterScenes(res.scenes ?? [])
      setSceneSource("llm")
      toast.success(`已精修第 ${sceneChapter.number} 章：${res.scene_count} 个场景`)
    } catch {
      toast.error("AI 精修失败，请稍后重试")
    } finally {
      setRefiningScenes(false)
    }
  }

  const rows = book?.rows ?? []
  const active =
    rows.find((r) => r.number === Number(params.get("chapter") || lastChapter)) ??
    rows.filter((r) => r.state === "written").at(-1) ??
    rows[0]
  const n = active?.number
  useEffect(() => {
    document.querySelector(".world-book .dir .pick")?.scrollIntoView?.({ block: "nearest" })
  }, [n])
  if (!book) return <p className="book-notice">正在读取章节…</p>
  const written = rows.filter((r) => r.state === "written")
  const draftCount = rows.filter((r) => r.state === "draft").length
  const volumes = new Map<string, BookChapter[]>()
  for (const row of rows) {
    const group = volumes.get(row.volume) ?? []
    group.push(row)
    volumes.set(row.volume, group)
  }
  const select = (chapter: number) => setParams({ chapter: String(chapter) })
  const related = book.threads.flatMap((t) => t.points.filter((p) => p.chapter === n).map((p) => ({ t, p })))
  const planned = book.seeds.filter(
    (s) => s.setup_chapter === n || s.payoff_chapter === n || s.echo_chapters?.includes(n),
  )
  const review =
    book.health?.foreshadowing.filter(
      (f) => (f.setup === n || f.payoff === n) && ["red", "yellow"].includes(f.level),
    ) ?? []
  const near = active ? similarChapter(active, rows) : null
  const pos = rows.indexOf(active)
  const beat = beats.chs.get(n)
  return (
    <div className="world-book">
      <BookNotice book={book} retry={retry} />
      <div className="bar">
        <div>
          <h1>作品大纲</h1>
          <small>
            {book.target > 0 ? "计划 " + book.target + " 章 · " : ""}已写 {written.length} 章 · 草稿 {draftCount}{" "}
            章
          </small>
        </div>
        <div className="tabs">
          <button className={!sceneView ? "active" : ""} onClick={() => setSceneView(false)}>
            章节对照
          </button>
          <button className={sceneView ? "active" : ""} onClick={() => setSceneView(true)}>
            场景摘录
          </button>
        </div>
      </div>
      {!active ? (
        <p className="empty">暂无章节或大纲。</p>
      ) : (
        <section className="sheet vbook">
          <aside className="vside dir">
            {[...volumes.entries()].map(([vol, group], i) => (
              <div key={vol}>
                <h3>
                  {vol} · {group.length} 章
                </h3>
                {beats.vols.get(i + 1) && (
                  <details>
                    <summary>卷目标与节拍</summary>
                    {beats.vols.get(i + 1)?.lines.map((v, j) => (
                      <p key={j} className="note">
                        {v}
                      </p>
                    ))}
                  </details>
                )}
                {group.map((r) => (
                  <button
                    key={r.number}
                    className={active === r ? "pick" : ""}
                    onClick={() => select(r.number)}
                    title={r.title}
                  >
                    <span className="volno">{String(r.number).padStart(2, "0")}</span>
                    <b>{r.title || "第 " + r.number + " 章"}</b>
                    {r.state === "written" ? (
                      <small>{r.words.toLocaleString()} 字</small>
                    ) : (
                      <span className="tag">{stateNames[r.state]}</span>
                    )}
                  </button>
                ))}
              </div>
            ))}
          </aside>
          <div className="vmain">
            <div className="ohero">
              <div className="flex">
                <h2>
                  第 {n} 章 {active.title || "未命名"}
                </h2>
                <span className={active.state === "written" ? "tag ok" : "tag"}>{stateNames[active.state]}</span>
              </div>
              <div className="flex">
                {!!active.words && (
                  <>
                    <small>{active.words.toLocaleString()} 字</small>
                    <ReadButton id={novelId} n={n} />
                  </>
                )}
                {active.state !== "planned" && (
                  <button className="btn brown" onClick={() => goWriteChapter(storyId, n)}>
                    <PenLine />
                    去稿纸
                  </button>
                )}
              </div>
            </div>
            <div className="vpad">
              {sceneView ? (
                active.state !== "written" ? (
                  <p className="empty">本章暂无正文可供摘录。</p>
                ) : (
                  <>
                    <div className="modtitle">
                      <h3>正文摘录</h3>
                      <button className="btn" onClick={() => openChapterScenes(n, active.title)}>
                        <Clapperboard />
                        场景拆解与精修
                      </button>
                    </div>
                    <Excerpts id={novelId} n={n} />
                  </>
                )
              ) : (
                <>
                  <div className="duo">
                    <section>
                      <h3>
                        <NotebookText />
                        {active.plan ? "原计划" : "章节规划"}
                      </h3>
                      <p>{active.plan || active.outline || "暂无对应的章节规划。"}</p>
                    </section>
                    <section>
                      <h3>
                        <Feather />
                        现稿进展
                      </h3>
                      <p>
                        {active.state === "written"
                          ? active.actual || "尚未提取本章事件，可查看正文。"
                          : active.state === "draft"
                            ? "疑似数字占位，暂未计入正文。"
                            : "尚未写入正文。"}
                      </p>
                    </section>
                  </div>
                  {near && (
                    <div className="move">
                      <div className="flex">
                        <GitBranch />
                        相似情节 · 请核对
                      </div>
                      <button onClick={() => select(near.number)}>
                        查看第 {near.number} 章<ChevronRight />
                      </button>
                      <small>{near.reason}</small>
                    </div>
                  )}
                  {active.outline && active.plan && active.outline !== active.plan && (
                    <details>
                      <summary>当前章纲</summary>
                      <p>{active.outline}</p>
                    </details>
                  )}
                  {beat && (
                    <details>
                      <summary>本章节拍</summary>
                      {beat.lines.map((s, i) => (
                        <p key={i}>{s}</p>
                      ))}
                    </details>
                  )}
                  {review.map((f, i) => (
                    <div className="proof" key={i}>
                      <div>
                        <span className="tag">待核对</span>
                        <b>{f.seed}</b>
                      </div>
                      <small>{f.label}</small>
                      {f.evidence?.map((e) => (
                        <ReadButton key={e.number} id={novelId} n={e.number} phrase={e.key} />
                      ))}
                    </div>
                  ))}
                  <div className="modtitle spaced">
                    <h3>
                      <Flag />
                      本章线索 <small>{related.length} 条</small>
                    </h3>
                    <button onClick={() => navigate("/foreshadowing/" + novelId)}>
                      全部伏笔
                      <ChevronRight />
                    </button>
                  </div>
                  <div className="rel">
                    {related.map(({ t, p }, i) => (
                      <button key={i} onClick={() => navigate(threadPath(novelId, t, n))}>
                        <span className="tag">{pointLabel[p.kind]}</span>
                        <span>{t.name}</span>
                        <small>{p.summary.slice(0, 42)}</small>
                        <ChevronRight />
                      </button>
                    ))}
                  </div>
                  {planned.length > 0 && (
                    <details className="planlist">
                      <summary>原计划在本章埋设或回收的伏笔</summary>
                      {planned.map((s, i) => (
                        <p key={i}>
                          {s.setup_chapter === n ? "计划埋设" : s.payoff_chapter === n ? "计划回收" : "计划呼应"}{" "}
                          {s.seed} {s.payoff_chapter === n && s.payoff}
                        </p>
                      ))}
                    </details>
                  )}
                </>
              )}
            </div>
            <div className="vstep">
              <button disabled={!pos} onClick={() => select(rows[pos - 1].number)}>
                <ChevronLeft />
                上一章
              </button>
              <button disabled={!rows[pos + 1]} onClick={() => select(rows[pos + 1].number)}>
                下一章 {rows[pos + 1]?.title}
                <ChevronRight />
              </button>
            </div>
          </div>
        </section>
      )}
      {reading && <BookReader id={novelId} n={reading} onClose={() => setReading(undefined)} />}
      {sceneChapter && (
        <AppModal
          variant="drawer"
          size="xl"
          title={`第 ${sceneChapter.number} 章 · 《${sceneChapter.title}》场景拆解`}
          description={
            sceneSource === "llm"
              ? `共 ${chapterScenes.length} 个场景 · AI 精修版`
              : `共 ${chapterScenes.length} 个场景 · 规则版分段（按需可精修）`
          }
          onClose={() => {
            generation.current++
            setSceneChapter(null)
          }}
          actions={
            <button
              type="button"
              onClick={refineChapterScenes}
              disabled={refiningScenes}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--c-brand)] bg-[var(--c-brand-faint)] px-3 text-xs font-medium text-[var(--c-brand-hover)] transition disabled:opacity-50"
            >
              {refiningScenes && <Loader2 size={12} className="animate-spin" />}
              {refiningScenes ? "精修中…" : "AI 精修"}
            </button>
          }
        >
          <div className="space-y-3 p-6">
            {scenesLoading ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-[var(--c-text-mute)]">
                <Loader2 size={15} className="animate-spin" />
                正在拆分本章场景…
              </div>
            ) : chapterScenes.length === 0 ? (
              <p className="py-10 text-center text-xs text-[var(--c-text-mute)]">
                本章暂未识别出独立场景，可点右上「AI 精修」按原文重新划界。
              </p>
            ) : (
              chapterScenes.map((scene) => (
                <SceneCard
                  key={scene.index}
                  scene={scene}
                  active={false}
                  borderColor={SCENE_BORDER_COLORS[scene.index % SCENE_BORDER_COLORS.length]}
                  onClick={() => setReading(sceneChapter.number)}
                />
              ))
            )}
          </div>
        </AppModal>
      )}
    </div>
  )
}
