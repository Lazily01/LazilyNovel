import { describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { resolveRelationStage, summarizePersonItems, classifyRelationState } from "../lib/personUtils"
import { buildFactionTopology } from "../lib/factionTopology"
import EntityModal from "../components/person/EntityModal"
import { PersonFolioInspector } from "../components/relations/PersonFolioInspector"

vi.mock("react-force-graph-2d", () => ({
  default: () => <div data-testid="mock-force-graph" />,
}))

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client")
  return {
    ...actual,
    fetchEntityProfile: vi.fn().mockResolvedValue({
      name: "许三观",
      type: "person",
      aliases: [],
      appearances: [{ chapters: [3], description: "光着膀子，膀子上的肉看上去还不少。" }],
      abilities: [],
      relations: [
        {
          other_person: "许玉兰",
          category: "family",
          stages: [
            { chapters: [5], relation_type: "熟人", evidences: ["走到女人面前"], evidence: "走到女人面前" },
            { chapters: [5, 31], relation_type: "夫妻", evidences: ["许玉兰嫁给了许三观"], evidence: "许玉兰嫁给了许三观" },
          ],
        },
      ],
      items: [
        { chapter: 3, item_name: "炒猪肝", item_type: "食物", action: "使用", description: "卖血后补身" },
        { chapter: 17, item_name: "炒猪肝", item_type: "食物", action: "使用", description: "再次卖血必点炒猪肝" },
        { chapter: 3, item_name: "黄酒", item_type: "饮品", action: "饮用", description: "两碗温黄酒" },
      ],
      experiences: [{ chapter: 3, summary: "去医院第一次卖血", type: "经历", location: "医院供血室" }],
      stats: { chapter_count: 29, first_chapter: 3 },
    }),
  }
})

vi.mock("../api/client/encyclopedia", async () => {
  const actual = await vi.importActual<typeof import("../api/client/encyclopedia")>("../api/client/encyclopedia")
  return {
    ...actual,
    fetchEncyclopediaEntries: vi.fn().mockResolvedValue({ entries: [] }),
  }
})

describe("personUtils & factionTopology", () => {
  it("resolves latest evolved relation stage instead of sticking to stages[0]", () => {
    const resolved = resolveRelationStage([
      { chapters: [5], relation_type: "熟人", evidences: ["初遇"], evidence: "初遇" },
      { chapters: [5, 19, 31], relation_type: "夫妻", evidences: ["相伴半生"], evidence: "相伴半生" },
    ])
    expect(resolved.initialType).toBe("熟人")
    expect(resolved.currentType).toBe("夫妻")
    expect(resolved.evolved).toBe(true)
    expect(resolved.evolutionLabel).toBe("熟人 → 夫妻")
    expect(resolved.firstChapter).toBe(5)
    expect(resolved.lastChapter).toBe(31)
    expect(resolved.latestEvidence).toBe("相伴半生")
    expect(classifyRelationState([{ relation_type: "熟人" }, { relation_type: "夫妻" }])).toBe("转变中")
  })

  it("deduplicates repeated person items across chapters and keeps latest description", () => {
    const items = summarizePersonItems([
      { chapter: 3, item_name: "炒猪肝", item_type: "食物", action: "点菜", description: "初吃炒猪肝" },
      { chapter: 28, item_name: "炒猪肝", item_type: "食物", action: "点菜", description: "进城前再吃炒猪肝" },
      { chapter: 5, item_name: "黄酒", item_type: "饮品", action: "温酒", description: "二两黄酒" },
    ])
    expect(items).toHaveLength(2)
    expect(items[0].item_name).toBe("炒猪肝")
    expect(items[0].count).toBe(2)
    expect(items[0].firstChapter).toBe(3)
    expect(items[0].lastChapter).toBe(28)
    expect(items[0].latestDescription).toBe("进城前再吃炒猪肝")
  })

  it("separates empty location noise from populated orgs, derives family clusters, and infers cross-faction bridges", () => {
    const res = buildFactionTopology(
      [
        { id: "丝厂", name: "丝厂", type: "工厂", member_count: 2 },
        { id: "卖血", name: "卖血", type: "社会习俗", member_count: 0 },
        { id: "丝厂大食堂", name: "丝厂大食堂", type: "食堂", member_count: 0 },
      ],
      {
        丝厂: [
          { person: "许三观", role: "送茧工", status: "在职" },
          { person: "林芬芳", role: "工人", status: "在职" },
        ],
      },
      [],
      [
        { id: "许三观", name: "许三观", type: "person", chapter_count: 29, org: "" },
        { id: "许玉兰", name: "许玉兰", type: "person", chapter_count: 21, org: "" },
        { id: "一乐", name: "一乐", type: "person", chapter_count: 15, org: "" },
      ],
      [
        { source: "许三观", target: "许玉兰", relation_type: "夫妻", weight: 8, chapters: [5, 31], category: "family" },
        { source: "许三观", target: "一乐", relation_type: "父子", weight: 7, chapters: [7, 31], category: "family" },
      ],
    )

    expect(res.archivedOrgs.map((o) => o.name)).toEqual(["卖血", "丝厂大食堂"])
    expect(res.populatedGroups.map((g) => g.id)).toEqual(["许三观一家", "丝厂"])
    expect(res.bridges).toHaveLength(1)
    expect(res.bridges[0].bridgePeople).toContain("许三观")
  })

  it("renders EntityModal with latest relation chip label (夫妻) and deduplicated items view", async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <EntityModal novelId="192" type="person" name="许三观" onClose={vi.fn()} />
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByText("许玉兰")).toBeInTheDocument())
    // Header strip must show current stage "夫妻" rather than stale "熟人"
    const headerChip = screen.getByRole("button", { name: /许玉兰/ })
    expect(headerChip.textContent).toContain("夫妻")

    // Switch to 物品 tab -> deduplicated count 2 (derived from 3 raw entries)
    await user.click(screen.getByRole("tab", { name: /物品/ }))
    await waitFor(() => expect(screen.getByText("2 件去重物品 · 累计 3 条记载")).toBeInTheDocument())
    expect(screen.getByText("×2")).toBeInTheDocument()
  })

  it("filters PersonFolioInspector items/experiences by chapterCap and drops mismatched stale profile", async () => {
    const user = userEvent.setup()
    const baseProps = {
      novelId: "192",
      selectedNode: { id: "许三观", name: "许三观", type: "person", chapter_count: 29, org: "丝厂" },
      selectedSummary: {
        name: "许三观",
        role: "main" as const,
        chapter_count: 29,
        first_chapter: 3,
        last_chapter: 31,
        relation_count: 14,
        foreshadow_count: 0,
        aliases: [],
        description: "主角",
      },
      profileLoading: false,
      chapterCap: 10,
      selectedNodeEdges: [],
      memberGroups: [],
      onSelectEdge: vi.fn(),
      onFocusPerson: vi.fn(),
      onOpenEntityDrawer: vi.fn(),
      onNavigatePersonHub: vi.fn(),
    }

    const { rerender } = render(
      <PersonFolioInspector
        {...baseProps}
        selectedProfile={{
          name: "林芬芳",
          type: "person",
          aliases: [],
          appearances: [],
          abilities: [],
          relations: [],
          items: [{ chapter: 3, item_name: "不应泄漏的丝巾", item_type: "服饰", action: "持有", description: "错位人物物品" }],
          experiences: [{ chapter: 3, summary: "不应泄漏的林芬芳经历", type: "经历", location: null }],
          stats: { chapter_count: 4, first_chapter: 3 },
        }}
      />,
    )

    // Stale mismatched profile must omit leaked count badges and stay empty
    expect(screen.getByRole("tab", { name: "物品" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "经历" })).toBeInTheDocument()
    await user.click(screen.getByRole("tab", { name: "物品" }))
    expect(screen.queryByText("不应泄漏的丝巾")).not.toBeInTheDocument()

    // Matched profile respects chapterCap=10 filtering
    rerender(
      <PersonFolioInspector
        {...baseProps}
        selectedProfile={{
          name: "许三观",
          type: "person",
          aliases: [],
          appearances: [],
          abilities: [],
          relations: [],
          items: [
            { chapter: 3, item_name: "炒猪肝", item_type: "食物", action: "使用", description: "第3章" },
            { chapter: 25, item_name: "未来章节药罐", item_type: "器具", action: "使用", description: "第25章应被隐藏" },
          ],
          experiences: [
            { chapter: 5, summary: "娶许玉兰", type: "经历", location: null },
            { chapter: 24, summary: "未来章节北上", type: "经历", location: null },
          ],
          stats: { chapter_count: 29, first_chapter: 3 },
        }}
      />,
    )

    expect(screen.getByRole("tab", { name: /物品\s*1/ })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: /经历\s*1/ })).toBeInTheDocument()
    expect(screen.getByText("炒猪肝")).toBeInTheDocument()
    expect(screen.queryByText("未来章节药罐")).not.toBeInTheDocument()
  })
})
