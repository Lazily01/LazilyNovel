import { describe, expect, it } from "vitest"
import type { PersonProfile } from "@/api/types"
import { buildCharacterThread, collectFootprints, currentRelationStage, rankRelations, relationPath } from "./personProfileViewModel"

const profile: PersonProfile = {
  name: "许三观",
  type: "person",
  aliases: [],
  appearances: [{ chapters: [1, 3], description: "瘦削" }],
  abilities: [{ chapter: 4, dimension: "生存", name: "卖血", description: "以卖血度过危机" }],
  relations: [
    {
      other_person: "许玉兰",
      category: "intimate",
      stages: [
        { chapters: [2], relation_type: "夫妻", evidences: ["成婚"], evidence: "成婚" },
        { chapters: [9], relation_type: "决裂", evidences: ["争吵"], evidence: "争吵" },
      ],
    },
    {
      other_person: "一乐",
      category: "family",
      stages: [{ chapters: [8], relation_type: "父子", evidences: [], evidence: "" }],
    },
  ],
  items: [{ chapter: 6, item_name: "血碗", item_type: "物品", action: "使用", description: "卖血用具" }],
  experiences: [
    { chapter: 5, summary: "进城卖血", type: "生存", location: "医院" },
    { chapter: 7, summary: "再次来到医院", type: "生存", location: "医院" },
  ],
  stats: { chapter_count: 7, first_chapter: 1, last_chapter: 9, relation_count: 2 },
}

describe("person profile view model", () => {
  it("combines every character dimension into one reverse-chronological thread", () => {
    const thread = buildCharacterThread(profile)
    expect(thread.map((event) => event.kind)).toEqual(["关系", "关系", "经历", "物品", "经历", "能力", "关系", "外貌"])
    expect(thread[0]).toMatchObject({ chapter: 9, title: "许玉兰 · 决裂", evidence: "争吵" })
    expect(thread.find((event) => event.kind === "经历" && event.chapter === 7)?.location).toBe("医院")
  })

  it("uses the latest relation stage and ranks changing relations first", () => {
    expect(currentRelationStage(profile.relations[0])?.relation_type).toBe("决裂")
    expect(rankRelations(profile)[0].other_person).toBe("许玉兰")
    expect(relationPath(profile.relations[0])).toEqual(["夫妻", "决裂"])
  })

  it("aggregates locations without discarding their latest chapter", () => {
    expect(collectFootprints(profile)).toEqual([{ name: "医院", chapter: 7, count: 2 }])
  })
})
