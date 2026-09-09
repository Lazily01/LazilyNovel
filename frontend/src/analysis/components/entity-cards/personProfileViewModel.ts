import type { PersonProfile } from "@/api/types"

export type CharacterThreadKind = "经历" | "关系" | "外貌" | "能力" | "物品"

export interface CharacterThreadEvent {
  id: string
  chapter: number
  chapters: number[]
  kind: CharacterThreadKind
  title: string
  detail: string
  evidence?: string
  location?: string | null
  relatedName?: string
  relatedType?: "person" | "item" | "location"
}

function normalizedChapters(chapters: number[] | undefined, fallback = 0): number[] {
  const values = (chapters ?? []).filter((chapter) => Number.isFinite(chapter) && chapter > 0)
  if (values.length > 0) return [...new Set(values)].sort((a, b) => a - b)
  return fallback > 0 ? [fallback] : []
}

function lastChapter(chapters: number[], fallback = 0): number {
  return chapters.length > 0 ? chapters[chapters.length - 1] : fallback
}

export function buildCharacterThread(profile: PersonProfile): CharacterThreadEvent[] {
  const events: CharacterThreadEvent[] = []

  profile.experiences.forEach((experience, index) => {
    const chapters = normalizedChapters(undefined, experience.chapter)
    events.push({
      id: `experience-${experience.chapter}-${index}`,
      chapter: experience.chapter,
      chapters,
      kind: "经历",
      title: experience.type || "人物经历",
      detail: experience.summary,
      location: experience.location,
      relatedName: experience.location ?? undefined,
      relatedType: experience.location ? "location" : undefined,
    })
  })

  profile.relations.forEach((relation) => {
    relation.stages.forEach((stage, index) => {
      const legacyChapter = (stage as { chapter?: number }).chapter ?? 0
      const chapters = normalizedChapters(stage.chapters, legacyChapter)
      const evidences = stage.evidences?.length
        ? stage.evidences
        : stage.evidence
          ? [stage.evidence]
          : []
      events.push({
        id: `relation-${relation.other_person}-${lastChapter(chapters)}-${index}`,
        chapter: chapters[0] ?? 0,
        chapters,
        kind: "关系",
        title: `${relation.other_person} · ${stage.relation_type || "关系变化"}`,
        detail: evidences[0] || `与 ${relation.other_person} 的关系被记录为${stage.relation_type || "关联"}。`,
        evidence: evidences[0],
        relatedName: relation.other_person,
        relatedType: "person",
      })
    })
  })

  profile.appearances.forEach((appearance, index) => {
    const legacyChapter = (appearance as { chapter?: number }).chapter ?? 0
    const chapters = normalizedChapters(appearance.chapters, legacyChapter)
    events.push({
      id: `appearance-${lastChapter(chapters)}-${index}`,
      chapter: chapters[0] ?? 0,
      chapters,
      kind: "外貌",
      title: "形象记录",
      detail: appearance.description,
    })
  })

  profile.abilities.forEach((ability, index) => {
    const chapters = normalizedChapters(undefined, ability.chapter)
    events.push({
      id: `ability-${ability.chapter}-${index}`,
      chapter: ability.chapter,
      chapters,
      kind: "能力",
      title: ability.dimension ? `${ability.dimension} · ${ability.name}` : ability.name,
      detail: ability.description || ability.name,
    })
  })

  profile.items.forEach((item, index) => {
    const chapters = normalizedChapters(undefined, item.chapter)
    events.push({
      id: `item-${item.item_name}-${item.chapter}-${index}`,
      chapter: item.chapter,
      chapters,
      kind: "物品",
      title: `${item.action || "关联"} · ${item.item_name}`,
      detail: item.description || `${profile.name}与${item.item_name}产生关联。`,
      relatedName: item.item_name,
      relatedType: "item",
    })
  })

  return events.sort((a, b) => b.chapter - a.chapter || a.kind.localeCompare(b.kind, "zh-CN"))
}

export function currentRelationStage(relation: PersonProfile["relations"][number]) {
  return relation.stages[relation.stages.length - 1]
}

export function relationPath(relation: PersonProfile["relations"][number]): string[] {
  return relation.stages.reduce<string[]>((path, stage) => {
    const type = stage.relation_type || "关联"
    if (path[path.length - 1] !== type) path.push(type)
    return path
  }, [])
}

export function relationEvidenceCount(relation: PersonProfile["relations"][number]): number {
  return relation.stages.reduce(
    (total, stage) => total + (stage.evidences?.length ?? (stage.evidence ? 1 : 0)),
    0,
  )
}

export function rankRelations(profile: PersonProfile): PersonProfile["relations"] {
  return [...profile.relations].sort((a, b) => {
    const stageDelta = relationPath(b).length - relationPath(a).length
    if (stageDelta !== 0) return stageDelta
    const aChapter = lastChapter(normalizedChapters(currentRelationStage(a)?.chapters))
    const bChapter = lastChapter(normalizedChapters(currentRelationStage(b)?.chapters))
    if (aChapter !== bChapter) return bChapter - aChapter
    return relationEvidenceCount(b) - relationEvidenceCount(a)
  })
}

export function collectFootprints(profile: PersonProfile): { name: string; chapter: number; count: number }[] {
  const footprints = new Map<string, { chapter: number; count: number }>()
  profile.experiences.forEach((experience) => {
    if (!experience.location) return
    const current = footprints.get(experience.location)
    footprints.set(experience.location, {
      chapter: Math.max(current?.chapter ?? 0, experience.chapter),
      count: (current?.count ?? 0) + 1,
    })
  })
  return [...footprints.entries()]
    .map(([name, value]) => ({ name, ...value }))
    .sort((a, b) => b.chapter - a.chapter)
}

export function chapterLabel(chapters: number[]): string {
  if (chapters.length === 0) return "设定期"
  if (chapters.length === 1) return `第 ${chapters[0]} 章`
  if (chapters.length <= 3) return chapters.map((chapter) => `第 ${chapter} 章`).join("、")
  return `第 ${chapters[0]}–${chapters[chapters.length - 1]} 章 · ${chapters.length} 次`
}
