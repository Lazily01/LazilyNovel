/**
 * PersonsPage — 人物页（设定集一级页面，核心资产）。
 *
 * 卡片墙：头像（名字首字 + 稳定配色）+ 角色标签 + 简介 + 出场/关系/伏笔统计。
 * 点击卡片 → 打开居中「人物档案」弹窗（外貌/关系/能力/时间线/统计/关系图/百科）。
 * 筛选：全部 / 主角 / 重要配角 / 消失预警（距末章 > 总章数 20% 未出场）。
 *
 * 设计稿 S5/S6。
 */
import { useEffect, useMemo, useState } from "react"
import { useParams } from "react-router-dom"
import { Users } from "lucide-react"
import { fetchPersons, type PersonSummary } from "@/api/client"
import PersonProfileModal from "@/components/person/PersonProfileModal"
import { cn } from "@/lib/utils"
import { recordTabVisit } from "@/lib/tabTracking"
import { PlanningSection, usePlanningAssets } from "../lib/planningAssets"
import { renderMd } from "../../lib/mdRender"

// 头像配色（按名字稳定 hash，同一人物永远同色）
const AVATAR_COLORS = [
  "linear-gradient(135deg,#14b8a6,#0d9488)",
  "linear-gradient(135deg,#d97706,#b45309)",
  "linear-gradient(135deg,#8b5cf6,#6d28d9)",
  "linear-gradient(135deg,#3b82f6,#2563eb)",
  "linear-gradient(135deg,#06b6d4,#0891b2)",
  "linear-gradient(135deg,#f59e0b,#d97706)",
  "linear-gradient(135deg,#10b981,#059669)",
  "linear-gradient(135deg,#ec4899,#be185d)",
]

const BAR_COLORS = ["#0d9488", "#b45309", "#6d28d9", "#2563eb", "#0891b2", "#d97706", "#059669", "#be185d"]

function pickColor(name: string): number {
  let h = 0
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0
  return h % AVATAR_COLORS.length
}

const ROLE_LABEL: Record<PersonSummary["role"], { label: string; cls: string }> = {
  main: { label: "主角", cls: "bg-emerald-50 text-emerald-700" },
  major: { label: "重要配角", cls: "bg-blue-50 text-blue-700" },
  minor: { label: "配角", cls: "bg-stone-100 text-stone-500" },
}

type Filter = "all" | "main" | "major" | "missing"

export default function PersonsPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const [profileName, setProfileName] = useState<string | null>(null)
  const [persons, setPersons] = useState<PersonSummary[]>([])
  const [totalChapters, setTotalChapters] = useState(0)
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState<Filter>("all")
  const [search, setSearch] = useState("")
  // 章节范围筛选（仅展示该范围内出场过的人物）
  const [chapterStart, setChapterStart] = useState<number | null>(null)
  const [chapterEnd, setChapterEnd] = useState<number | null>(null)
  // 规划资产：圣经主角卡/配角/情绪代理人 + 角色DNA文档（建书时设定）
  const { bible, docs } = usePlanningAssets(novelId)
  const protagonist = bible?.protagonist
  const cast = bible?.supporting_cast ?? []
  const agents = bible?.emotion_agents ?? []

  // 记录 tab 访问（仅挂载时上报一次）
  useEffect(() => {
    recordTabVisit("persons")
  }, [])

  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setLoading(true)
    fetchPersons(novelId, chapterStart || undefined, chapterEnd || undefined)
      .then((res) => {
        if (cancelled) return
        setPersons(res.persons)
        setTotalChapters(res.total_chapters)
      })
      .catch(() => {
        if (!cancelled) setPersons([])
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId, chapterStart, chapterEnd])

  const filtered = useMemo(() => {
    let rows = persons
    if (filter === "main") rows = rows.filter((p) => p.role === "main")
    if (filter === "major") rows = rows.filter((p) => p.role === "major")
    if (filter === "missing") {
      // 消失预警：距末章超过总章数 20% 未出场，且非主角
      const gap = Math.max(Math.floor(totalChapters * 0.2), 5)
      rows = rows.filter((p) => p.role !== "main" && p.last_chapter > 0 && totalChapters - p.last_chapter >= gap)
    }
    if (search.trim()) {
      const q = search.trim().toLowerCase()
      rows = rows.filter(
        (p) => p.name.toLowerCase().includes(q) || p.description.toLowerCase().includes(q),
      )
    }
    return rows
  }, [persons, filter, search, totalChapters])

  const missingCount = useMemo(() => {
    if (!totalChapters) return 0
    const gap = Math.max(Math.floor(totalChapters * 0.2), 5)
    // last_chapter===0 = 设定人物（建书种子，尚未出场），不参与消失预警
    return persons.filter((p) => p.role !== "main" && p.last_chapter > 0 && totalChapters - p.last_chapter >= gap).length
  }, [persons, totalChapters])

  const mainCount = persons.filter((p) => p.role === "main").length
  const majorCount = persons.filter((p) => p.role === "major").length

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl px-6 sm:px-8 py-6">
        {/* 页头：eyebrow + 衬线大标题 + 总数（设计稿 S5） */}
        <div className="flex items-end justify-between gap-4">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-600">
              设定集 · 人物
            </div>
            <h1 className="font-display mt-2 text-[28px] font-bold leading-tight text-stone-900">
              人物
            </h1>
            <p className="mt-1.5 max-w-lg text-[13px] leading-relaxed text-stone-500">
              你的故事里最重要的资产。写对白、写互动前，来这里看一眼他/她的现状。
            </p>
          </div>
          <div className="shrink-0 text-right">
            <div className="font-display text-3xl font-bold tabular-nums text-stone-900">{persons.length}</div>
            <div className="text-[10px] uppercase tracking-wider text-stone-400">位人物</div>
          </div>
        </div>

        {/* 规划人设（故事圣经 + 角色DNA）：与下方抽取事实对照 */}
        {(protagonist || cast.length > 0 || docs.dna) && (
          <div className="mt-5">
            <PlanningSection title="规划人设（建书时设定）">
              {protagonist?.name && (
                <div className="rounded-md border border-amber-200/60 bg-[var(--c-surface)] px-3.5 py-3">
                  <div className="flex items-center gap-2">
                    <span className="font-display text-[15px] font-bold text-stone-900">{protagonist.name}</span>
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">主角</span>
                    {bible?.platform && <span className="text-[10px] text-stone-400">{bible.platform}</span>}
                  </div>
                  <div className="mt-1.5 grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
                    {[
                      ['personality', '性格'],
                      ['motivation', '动机'],
                      ['fear', '核心恐惧'],
                      ['desire', '内心渴望'],
                      ['speech', '说话节奏'],
                      ['senses', '感知清单'],
                    ].map(([k, label]) =>
                      protagonist[k] ? (
                        <p key={k} className="text-[11.5px] leading-relaxed text-stone-600">
                          <b className="font-semibold text-stone-800">{label}</b>：{String(protagonist[k])}
                        </p>
                      ) : null,
                    )}
                  </div>
                </div>
              )}
              {cast.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {cast.map((c, i) => (
                    <span key={i} className="rounded-full border border-stone-200 bg-[var(--c-surface)] px-2.5 py-1 text-[11px] text-stone-600">
                      <b className="font-semibold text-stone-800">{c.name}</b>
                      {c.role && <span>（{c.role}）</span>}
                    </span>
                  ))}
                  {agents.map((a, i) => (
                    <span key={`a${i}`} className="rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 text-[11px] text-amber-700">
                      {a.name} · 情绪代理人
                    </span>
                  ))}
                </div>
              )}
              {docs.dna && (
                <details className="mt-2">
                  <summary className="cursor-pointer text-[11px] font-semibold text-stone-500 transition hover:text-stone-800">
                    角色DNA档案（完整）
                  </summary>
                  <div className="pm-md mt-2 max-h-80 overflow-y-auto rounded-md border border-stone-200 bg-[var(--c-surface)] p-3.5"
                    dangerouslySetInnerHTML={{ __html: renderMd(docs.dna) }}
                  />
                </details>
              )}
            </PlanningSection>
          </div>
        )}

        {/* 筛选胶囊 */}
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button
            onClick={() => setFilter("all")}
            className={cn(
              "rounded-full px-3 py-1.5 text-xs transition-all",
              filter === "all"
                ? "bg-emerald-600 font-medium text-white shadow-sm"
                : "border border-stone-200 bg-[var(--c-surface)] text-stone-600 hover:border-emerald-300 hover:text-emerald-700",
            )}
          >
            全部 {persons.length}
          </button>
          <button
            onClick={() => setFilter("main")}
            className={cn(
              "rounded-full px-3 py-1.5 text-xs transition-all",
              filter === "main"
                ? "bg-emerald-600 font-medium text-white shadow-sm"
                : "border border-stone-200 bg-[var(--c-surface)] text-stone-600 hover:border-emerald-300 hover:text-emerald-700",
            )}
          >
            主角 {mainCount}
          </button>
          <button
            onClick={() => setFilter("major")}
            className={cn(
              "rounded-full px-3 py-1.5 text-xs transition-all",
              filter === "major"
                ? "bg-emerald-600 font-medium text-white shadow-sm"
                : "border border-stone-200 bg-[var(--c-surface)] text-stone-600 hover:border-emerald-300 hover:text-emerald-700",
            )}
          >
            重要配角 {majorCount}
          </button>
          <button
            onClick={() => setFilter("missing")}
            className={cn(
              "rounded-full px-3 py-1.5 text-xs transition-all",
              filter === "missing"
                ? "bg-amber-500 font-medium text-white shadow-sm"
                : "border border-amber-200 bg-amber-50 text-amber-700 hover:border-amber-300",
            )}
          >
            消失预警 {missingCount}
          </button>
        </div>

        {/* 下划线搜索 */}
        <div className="mt-4 flex flex-wrap items-center gap-4">
          <div className="flex max-w-[300px] items-center border-b-[1.5px] border-stone-200 px-0.5 py-1.5 transition-colors focus-within:border-emerald-500">
            <svg
              className="mr-2 h-[15px] w-[15px] shrink-0 text-stone-400"
              viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
              strokeLinecap="round" strokeLinejoin="round"
            >
              <circle cx="11" cy="11" r="8" />
              <path d="m21 21-4.3-4.3" />
            </svg>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索人物…"
              className="w-full border-none bg-transparent text-[13px] text-stone-900 outline-none placeholder:text-stone-400"
            />
          </div>
          {/* 章节范围筛选 */}
          <div className="flex items-center gap-1.5 text-xs text-stone-500">
            <span className="text-[10px] uppercase tracking-wider text-stone-400">章节</span>
            <input
              type="number"
              min={1}
              value={chapterStart ?? ""}
              onChange={(e) => setChapterStart(e.target.value ? Number(e.target.value) : null)}
              placeholder="起"
              className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
            />
            <span className="text-stone-300">–</span>
            <input
              type="number"
              min={1}
              value={chapterEnd ?? ""}
              onChange={(e) => setChapterEnd(e.target.value ? Number(e.target.value) : null)}
              placeholder="止"
              className="w-14 rounded-md border border-stone-200 bg-[var(--c-surface)] px-1.5 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-emerald-300"
            />
            {(chapterStart || chapterEnd) && (
              <button
                onClick={() => { setChapterStart(null); setChapterEnd(null); }}
                className="text-stone-400 hover:text-rose-500 transition"
                title="清除章节筛选"
              >
                ✕
              </button>
            )}
          </div>
        </div>

        {/* 内容 */}
        {loading ? (
          <div className="flex flex-col items-center justify-center gap-3 py-24 text-stone-400">
            <span className="text-sm">正在整理人物…</span>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 py-24 text-stone-400">
            <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-stone-100">
              <Users size={24} strokeWidth={1.5} className="text-stone-300" />
            </div>
            <p className="text-xs text-stone-500">
              {persons.length === 0
                ? "还没有提取到人物。完成章节分析后，人物会自动出现在这里。"
                : "当前筛选无结果"}
            </p>
          </div>
        ) : (
          <div className="mt-5 grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-3">
            {filtered.map((p) => {
              const idx = pickColor(p.name)
              const role = ROLE_LABEL[p.role]
              const missing =
                p.role !== "main" &&
                p.last_chapter > 0 &&
                totalChapters - p.last_chapter >= Math.max(Math.floor(totalChapters * 0.2), 5)
              return (
                <button
                  key={p.name}
                  onClick={() => setProfileName(p.name)}
                  className="group relative overflow-hidden rounded-2xl border border-stone-200/80 bg-[var(--c-surface)] p-4 text-left transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300 hover:shadow-[0_12px_28px_-12px_rgba(24,39,32,0.15)]"
                >
                  <span
                    className="absolute inset-y-0 left-0 w-[4px]"
                    style={{ background: BAR_COLORS[idx] }}
                  />
                  {missing && (
                    <span className="absolute right-3.5 top-3.5 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700">
                      消失 {totalChapters - p.last_chapter} 章
                    </span>
                  )}
                  <div className="flex items-center gap-3">
                    <span
                      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full font-display text-lg font-bold text-white"
                      style={{ background: AVATAR_COLORS[idx], boxShadow: "inset 0 -6px 12px rgba(0,0,0,0.15)" }}
                    >
                      {p.name.slice(0, 1)}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate font-display text-[16px] font-bold text-stone-900">
                        {p.name}
                      </span>
                      <span className={cn("mt-0.5 inline-block rounded-full px-2 py-0.5 text-[10px] font-medium", role.cls)}>
                        {role.label}
                      </span>
                    </span>
                  </div>
                  <p className="mt-2.5 line-clamp-2 min-h-[40px] text-xs leading-relaxed text-stone-500">
                    {p.description || "暂无人物简介"}
                  </p>
                  <div className="mt-3 flex gap-5 border-t border-stone-100 pt-2.5">
                    <span className="text-[10px] text-stone-400">
                      <b className="font-display text-sm font-bold text-stone-900">{p.chapter_count}</b>{" "}
                      出场章
                    </span>
                    <span className="text-[10px] text-stone-400">
                      <b className="font-display text-sm font-bold text-stone-900">{p.relation_count}</b>{" "}
                      关系
                    </span>
                    <span className="text-[10px] text-stone-400">
                      <b
                        className={cn(
                          "font-display text-sm font-bold",
                          p.foreshadow_count > 0 ? "text-amber-600" : "text-stone-900",
                        )}
                      >
                        {p.foreshadow_count}
                      </b>{" "}
                      关联伏笔
                    </span>
                  </div>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {profileName && novelId && (
        <PersonProfileModal novelId={novelId} name={profileName} onClose={() => setProfileName(null)} />
      )}
    </div>
  )
}
