import { describe, it, expect } from "vitest"
import { buildIndex, makeThreads, numberedPlans } from "../lib/worldIndex"
import type { ForeshadowingItem } from "../api/client"
import type { Chapter } from "../../lib/api/chapters"

const clue: ForeshadowingItem = {
  name: "借据",
  status: "paid_off",
  first_chapter: 1,
  last_chapter: 4,
  related: [],
  content: "原件的去向",
  chapter_count: 3,
  last_payoff_chapter: 4,
  trail: [
    { chapter: 1, kind: "planted", quote: "不见了", summary: "" },
    { chapter: 2, kind: "advanced", quote: "", summary: "有人翻过抽屉" },
    { chapter: 4, kind: "paid_off", quote: "找到了", summary: "已找到" },
  ],
}
describe("全书索引", () => {
  it("保持同名线索的独立身份，跨度中的空章不补节点", () => {
    const data = makeThreads(
      [
        { ...clue, canonical_id: "one" },
        { ...clue, canonical_id: "two" },
      ],
      new Set(),
    )
    expect(data.map((t) => t.key)).toEqual(["one", "two"])
    expect(data[0].points.map((p) => p.chapter)).toEqual([1, 2, 4])
  })
  it("草稿不会让线索提前回收，也不把说明当原文", () => {
    const rows = makeThreads([clue], new Set([4]))
    expect(rows[0].status).toBe("pending")
    expect(rows[0].points.at(-1)?.quote).toBe("")
    expect(makeThreads([clue], new Set([1]))).toEqual([])
  })
  it("不把作者撤回的回收标为已解决", () => {
    const rows = makeThreads([{ ...clue, status: "pending" }], new Set())
    expect(rows[0].points.at(-1)?.kind).toBe("review")
  })
  it("区分原计划和当前目录，明确编号才拆分", () => {
    const plans = numberedPlans({ opening: "第1章，寄信。第2章，错过末班车。", ending: "归来" })
    expect([...plans.keys()]).toEqual([1, 2])
    expect(plans.get(2)).toContain("错过末班车")
  })
  it("保留章节缺口、无正文的规划及最后的行动", () => {
    const ch = [
      { chapter_number: 1, word_count: 2000 },
      { chapter_number: 4, word_count: 5 },
    ] as Chapter[]
    const res = buildIndex(
      ch,
      [],
      {
        blueprint: { foreshadowing: [{ seed: "寄信", setup_chapter: 1, payoff_chapter: 8 }] },
        total_words: 2005,
        length_type: "short",
      },
      {
        drafts: [{ number: 4, chars: 5, title: "", evidence: [] }],
        summary: { target_words: 2000, total: 0, written: 1, red: 0, green: 0, yellow: 0 },
        characters: [],
        chapters: [],
        gaps: [],
        foreshadowing: [],
      },
      [],
      [
        { chapter: 1, summary: "离开", type: "旅行" },
        { chapter: 1, summary: "结识", type: "关系变化" },
      ],
      [],
      [],
    )
    expect(res.rows.map((r) => [r.number, r.state])).toEqual([
      [1, "written"],
      [4, "draft"],
      [8, "planned"],
    ])
    expect(res.rows[0].actual).toBe("离开")
  })
})
