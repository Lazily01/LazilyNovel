import type { PersonProfile } from "@/api/types"

export interface AggregatedPersonItem {
  item_name: string
  item_type: string
  count: number
  firstChapter: number
  lastChapter: number
  chapters: number[]
  latestAction: string
  latestDescription: string
}

export interface ResolvedRelationInfo {
  initialType: string
  currentType: string
  evolved: boolean
  evolutionLabel: string
  firstChapter: number
  lastChapter: number
  allChapters: number[]
  latestEvidence: string
}

const HOSTILE_TYPES = new Set(["敌对", "情敌", "宿敌", "仇人", "对手"])
const INTIMATE_TYPES = new Set([
  "夫妻", "恋人", "爱慕", "父子", "母女", "母子", "父女",
  "兄弟", "姐妹", "兄妹", "姐弟", "祖孙", "叔侄", "师徒",
  "结拜兄弟", "朋友", "表亲", "血脉", "收养", "监护",
])

export const RELATION_STATE_STYLES: Record<string, { text: string; bg: string; color: string }> = {
  亲密: { text: "亲密", bg: "rgb(63 107 84 / 0.14)", color: "#2f6b48" },
  紧张: { text: "紧张", bg: "rgb(168 56 59 / 0.14)", color: "#a54532" },
  恶化: { text: "恶化", bg: "rgb(168 56 59 / 0.20)", color: "#a54532" },
  修复中: { text: "修复中", bg: "rgb(180 83 9 / 0.14)", color: "#b45309" },
  转变中: { text: "转变中", bg: "var(--c-brand-faint)", color: "var(--c-brand-hover)" },
  稳定: { text: "稳定", bg: "var(--c-surface)", color: "var(--c-text-soft)" },
}

/**
 * 将同人物跨章多次出现的同名物品归并成高信噪比的去重条目，
 * 统计总出现次数、起止章数并保留最新描写。
 */
export function summarizePersonItems(items: PersonProfile["items"] | undefined | null): AggregatedPersonItem[] {
  const byName = new Map<string, AggregatedPersonItem>()
  for (const raw of items ?? []) {
    const name = (raw.item_name || "").trim()
    if (!name) continue
    const ch = Number(raw.chapter) || 0
    const prev = byName.get(name)
    const desc = (raw.description || "").trim()
    const action = (raw.action || desc || "").trim()
    if (!prev) {
      byName.set(name, {
        item_name: name,
        item_type: (raw.item_type || "物品").trim() || "物品",
        count: 1,
        firstChapter: ch > 0 ? ch : 0,
        lastChapter: ch > 0 ? ch : 0,
        chapters: ch > 0 ? [ch] : [],
        latestAction: action,
        latestDescription: desc,
      })
      continue
    }
    prev.count += 1
    if (ch > 0 && !prev.chapters.includes(ch)) {
      prev.chapters.push(ch)
      prev.chapters.sort((a, b) => a - b)
    }
    if (ch > 0 && (prev.firstChapter === 0 || ch < prev.firstChapter)) {
      prev.firstChapter = ch
    }
    if (ch >= prev.lastChapter) {
      if (ch > 0) prev.lastChapter = ch
      if (raw.item_type && (!prev.item_type || prev.item_type === "物品")) {
        prev.item_type = raw.item_type.trim()
      }
      if (desc) prev.latestDescription = desc
      if (action) prev.latestAction = action
    }
  }
  return Array.from(byName.values()).sort((a, b) => {
    if (b.count !== a.count) return b.count - a.count
    if (b.lastChapter !== a.lastChapter) return b.lastChapter - a.lastChapter
    return a.firstChapter - b.firstChapter
  })
}

/**
 * 解析一段关系的多阶段演进：取末期作为当前关系定位（修复取 stages[0] 导致阶段滞后的缺陷），
 * 并保留初遇→现况的变化轨迹与最新原句证据。
 */
export function resolveRelationStage(
  stages: PersonProfile["relations"][number]["stages"] | undefined | null,
): ResolvedRelationInfo {
  const list = stages ?? []
  if (list.length === 0) {
    return {
      initialType: "",
      currentType: "关联",
      evolved: false,
      evolutionLabel: "关联",
      firstChapter: 0,
      lastChapter: 0,
      allChapters: [],
      latestEvidence: "",
    }
  }
  const nonEmptyTypes = list.map((s) => (s.relation_type || "").trim()).filter(Boolean)
  const initialType = nonEmptyTypes[0] ?? ""
  const currentType = nonEmptyTypes[nonEmptyTypes.length - 1] ?? "关联"
  const evolved = Boolean(initialType && currentType && initialType !== currentType)
  const allChaptersSet = new Set<number>()
  for (const s of list) {
    for (const ch of s.chapters ?? []) {
      if (ch > 0) allChaptersSet.add(ch)
    }
  }
  const allChapters = Array.from(allChaptersSet).sort((a, b) => a - b)
  let latestEvidence = ""
  for (let i = list.length - 1; i >= 0; i--) {
    const ev = (list[i].evidence || list[i].evidences?.[0] || "").trim()
    if (ev) {
      latestEvidence = ev
      break
    }
  }
  return {
    initialType,
    currentType,
    evolved,
    evolutionLabel: evolved ? `${initialType} → ${currentType}` : currentType,
    firstChapter: allChapters[0] ?? 0,
    lastChapter: allChapters[allChapters.length - 1] ?? 0,
    allChapters,
    latestEvidence,
  }
}

export function classifyRelationState(stages: { relation_type?: string }[] | undefined | null): string {
  const types = (stages ?? []).map((s) => (s.relation_type || "").trim()).filter(Boolean)
  if (types.length === 0) return ""
  const first = types[0]
  const last = types[types.length - 1]
  if (HOSTILE_TYPES.has(last)) return INTIMATE_TYPES.has(first) ? "恶化" : "紧张"
  if (HOSTILE_TYPES.has(first) && INTIMATE_TYPES.has(last)) return "修复中"
  if (first !== last) return "转变中"
  return INTIMATE_TYPES.has(last) ? "亲密" : "稳定"
}

export function formatChapterSpan(first: number, last: number): string {
  if (first <= 0 && last <= 0) return ""
  if (first === last || last <= 0) return `第 ${first || last} 章`
  return `第 ${first}–${last} 章`
}
