import { useCallback, useEffect, useState } from "react"
import { useNavigate, useParams, useSearchParams } from "react-router-dom"
import { Loader2 } from "lucide-react"
import { fetchEntityProfile, fetchGraphData, fetchNovel, fetchPersons, type PersonSummary } from "../api/client"
import type { PersonProfile } from "../api/types"
import EntityModal from "../components/person/EntityModal"
import { EntityCardDrawer } from "../components/entity-cards/EntityCardDrawer"
import { PersonChapterWorkspace } from "../components/person/PersonChapterWorkspace"
import { goPath } from "../lib/mainBridge"
import { useChapterRangeStore } from "../stores/chapterRangeStore"
import { useEntityCardStore } from "../stores/entityCardStore"
import { useVisualizationFocusStore } from "../stores/visualizationFocusStore"

/**
 * 人物档案工作台（去弹窗干扰：左名册 + 右平铺编辑部档案 + 按需 Side Peek 抽屉）。
 * 完整力导向关系图谱迁移到独立的《关系与势力》工作区（/graph/:novelId）。
 */
export default function PersonHubPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { chapterStart, chapterEnd, setAnalyzedRange, resetForNovel } = useChapterRangeStore()
  const focusPerson = useVisualizationFocusStore((s) => s.focusPerson)
  const setFocusPerson = useVisualizationFocusStore((s) => s.setFocusPerson)
  const openEntityCard = useEntityCardStore((s) => s.openCard)
  const closeEntityCard = useEntityCardStore((s) => s.close)

  const [persons, setPersons] = useState<PersonSummary[]>([])
  const [chapterPersonNames, setChapterPersonNames] = useState<string[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [initialError, setInitialError] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [profile, setProfile] = useState<PersonProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(false)
  const [peekTarget, setPeekTarget] = useState<{ name: string; initialTab: "bio" | "tl" } | null>(null)
  const [novelTitle, setNovelTitle] = useState("")

  useEffect(() => {
    resetForNovel(novelId ?? "")
    closeEntityCard()
    setPeekTarget(null)
  }, [novelId, resetForNovel, closeEntityCard])

  // 加载名册与当前书在分析区间内的出场人物名单
  useEffect(() => {
    if (!novelId) return
    let cancelled = false
    setInitialLoading(true)
    setInitialError(null)

    void Promise.allSettled([
      fetchNovel(novelId),
      fetchPersons(novelId),
      fetchGraphData(novelId),
    ]).then(([novelRes, personsRes, graphRes]) => {
      if (cancelled) return
      if (novelRes.status === "fulfilled") setNovelTitle(novelRes.value.title)
      else setNovelTitle("")

      if (personsRes.status === "fulfilled") {
        setPersons(personsRes.value.persons)
      } else {
        setInitialError("人物档案加载失败")
      }

      if (graphRes.status === "fulfilled") {
        const g = graphRes.value
        const nodes = (g.nodes ?? []) as { id: string }[]
        setChapterPersonNames(nodes.map((n) => n.id))
        const range = g.analyzed_range as number[] | undefined
        if (range && range[0] > 0) setAnalyzedRange(range[0], range[1])
      }
      setInitialLoading(false)
    })

    return () => {
      cancelled = true
    }
  }, [novelId, setAnalyzedRange])

  // 默认选中：优先响应 ?person= / focusPerson，其次名册首位
  useEffect(() => {
    const queryPerson = searchParams.get("person")
    if (queryPerson && persons.some((p) => p.name === queryPerson)) {
      setSelected(queryPerson)
      return
    }
    if (focusPerson) {
      setSelected(focusPerson)
      setFocusPerson(null)
      return
    }
    if (!selected && persons.length > 0) {
      setSelected(persons[0].name)
    }
  }, [persons, selected, searchParams, focusPerson, setFocusPerson])

  // 按选中人物读取完整档案
  useEffect(() => {
    if (!novelId || !selected) {
      setProfile(null)
      return
    }
    let cancelled = false
    setProfileLoading(true)
    fetchEntityProfile(novelId, selected, "person")
      .then((res) => {
        if (cancelled) return
        setProfile(res && (res as unknown as PersonProfile).type === "person" ? (res as unknown as PersonProfile) : null)
      })
      .catch(() => {
        if (!cancelled) setProfile(null)
      })
      .finally(() => {
        if (!cancelled) setProfileLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [novelId, selected])

  const selectedSummary = selected ? persons.find((p) => p.name === selected) ?? null : null
  const selectPerson = useCallback((name: string) => setSelected(name), [])

  if (initialLoading) {
    return (
      <div className="flex h-64 items-center justify-center text-[var(--c-text-mute)]">
        <Loader2 className="animate-spin" />
      </div>
    )
  }
  if (initialError) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-[var(--c-text-mute)]">
        {initialError}
      </div>
    )
  }

  return (
    <div className="h-full min-h-[540px]">
      <PersonChapterWorkspace
        embedded
        bookTitle={novelTitle || "当前作品"}
        chapterLabel={chapterStart === chapterEnd ? `第 ${chapterEnd} 章` : `第 ${chapterStart}–${chapterEnd} 章`}
        selected={selected}
        summary={selectedSummary}
        profile={profile}
        loading={profileLoading}
        persons={persons}
        chapterPersonNames={chapterPersonNames}
        onSelectPerson={selectPerson}
        onOpenTimeline={() => selected && setPeekTarget({ name: selected, initialTab: "tl" })}
        onOpenEvidence={() => selected && setPeekTarget({ name: selected, initialTab: "bio" })}
        onOpenItem={(itemName) => openEntityCard(itemName, "item")}
        onOpenGraph={() => {
          if (!novelId) return
          const target = selected ? `?focus=${encodeURIComponent(selected)}` : ""
          navigate(`/graph/${novelId}${target}`)
        }}
        onClose={() => goPath(`/story/${novelId}?chapter=${chapterEnd}`)}
      />

      {peekTarget && novelId && (
        <EntityModal
          novelId={novelId}
          type="person"
          name={peekTarget.name}
          initialTab={peekTarget.initialTab}
          onClose={() => setPeekTarget(null)}
        />
      )}

      {novelId && <EntityCardDrawer novelId={novelId} />}
    </div>
  )
}
