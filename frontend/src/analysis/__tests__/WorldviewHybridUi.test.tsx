import { describe, expect, it, vi, beforeEach } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { STUDIO_TABS, activeNavKey, activeStudioTab } from "../app/AnalysisNav"
import { AnalysisLayout } from "../app/AnalysisLayout"
import { WorldActionsProvider } from "../app/WorldActionsContext"
import { PersonChapterWorkspace } from "../components/person/PersonChapterWorkspace"
import { PersonContinuityCard } from "../components/person/PersonContinuityCard"
import EncyclopediaPage from "../pages/EncyclopediaPage"
import PlotHubPage from "../pages/PlotHubPage"
import RelationsHubPage from "../pages/RelationsHubPage"

const mockFetchEncyclopediaEntries = vi.fn()
const mockListEntityOverrides = vi.fn()
const mockFetchConceptDetail = vi.fn()
const mockFetchEntityProfile = vi.fn()
const mockFetchGraphData = vi.fn()
const mockFetchPersons = vi.fn()
const mockFetchFactionsData = vi.fn()
const mockFetchNovel = vi.fn()
const mockFetchForeshadowing = vi.fn()
const mockFetchLocationConflicts = vi.fn()
const mockFetchTimelineData = vi.fn()

vi.mock("react-force-graph-2d", () => ({
  default: () => <div data-testid="mock-force-graph" />,
}))

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client")
  return {
    ...actual,
    fetchEncyclopediaEntries: (...args: unknown[]) => mockFetchEncyclopediaEntries(...args),
    listEntityOverrides: (...args: unknown[]) => mockListEntityOverrides(...args),
    fetchGraphData: (...args: unknown[]) => mockFetchGraphData(...args),
    fetchPersons: (...args: unknown[]) => mockFetchPersons(...args),
    fetchFactionsData: (...args: unknown[]) => mockFetchFactionsData(...args),
    fetchEntityProfile: (...args: unknown[]) => mockFetchEntityProfile(...args),
    fetchNovel: (...args: unknown[]) => mockFetchNovel(...args),
    fetchForeshadowing: (...args: unknown[]) => mockFetchForeshadowing(...args),
    fetchLocationConflicts: (...args: unknown[]) => mockFetchLocationConflicts(...args),
    fetchTimelineData: (...args: unknown[]) => mockFetchTimelineData(...args),
  }
})

vi.mock("@/api/client/encyclopedia", async () => {
  const actual = await vi.importActual<typeof import("../api/client/encyclopedia")>("../api/client/encyclopedia")
  return {
    ...actual,
    fetchEncyclopediaEntries: (...args: unknown[]) => mockFetchEncyclopediaEntries(...args),
    fetchConceptDetail: (...args: unknown[]) => mockFetchConceptDetail(...args),
  }
})

describe("Worldview Consensus Studio Redesign", () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it("exposes 6 single-row top studio tabs and preserves deep-route highlighting", () => {
    const paths = STUDIO_TABS.map((t) => t.path)
    expect(paths).toEqual(["/overview", "/chapmap", "/persons", "/graph", "/foreshadowing", "/encyclopedia"])

    expect(activeNavKey("/graph/191")).toBe("graph")
    expect(activeNavKey("/factions/191")).toBe("factions")
    expect(activeNavKey("/timeline/191")).toBe("timeline")
    expect(activeNavKey("/conflicts/191")).toBe("foreshadowing")

    expect(activeStudioTab("/style/191")).toBe("overview")
    expect(activeStudioTab("/scenes/191")).toBe("chapmap")
    expect(activeStudioTab("/factions/191")).toBe("graph")
    expect(activeStudioTab("/timeline/191")).toBe("foreshadowing")
    expect(activeStudioTab("/hub/191")).toBe("encyclopedia")
  })

  it("keeps clicked memory-only characters inside 记忆人物 instead of moving them to 区间出场", () => {
    const persons = [
      { name: "周野", role: "main" as const, chapter_count: 3, aliases: [], first_chapter: 1, last_chapter: 3, relation_count: 1, foreshadow_count: 1, description: "" },
      { name: "陈站长", role: "minor" as const, chapter_count: 0, aliases: [], first_chapter: 0, last_chapter: 0, relation_count: 0, foreshadow_count: 0, description: "" },
    ]
    const { container } = render(
      <PersonChapterWorkspace
        embedded
        bookTitle="末班车第十三人"
        chapterLabel="第 1–3 章"
        selected="陈站长"
        summary={persons[1]}
        profile={null}
        loading={false}
        persons={persons}
        chapterPersonNames={["周野"]}
        onSelectPerson={vi.fn()}
        onOpenTimeline={vi.fn()}
        onOpenGraph={vi.fn()}
      />,
    )

    const groups = container.querySelectorAll(".pcw-cast-group")
    expect(groups).toHaveLength(2)
    expect(groups[0].textContent).toContain("区间出场")
    expect(groups[0].textContent).toContain("周野")
    expect(groups[0].textContent).not.toContain("陈站长")
    expect(groups[1].textContent).toContain("记忆人物")
    expect(groups[1].textContent).toContain("陈站长")
  })

  it("reads chapter 0 planning attributes alongside live appearances, renders experiences & items, and hides absent empty blocks", async () => {
    const user = userEvent.setup()
    const onOpenItem = vi.fn()
    render(
      <PersonContinuityCard
        live
        name="周野"
        summary={{
          name: "周野",
          role: "main",
          chapter_count: 3,
          aliases: [],
          first_chapter: 1,
          last_chapter: 3,
          relation_count: 1,
          foreshadow_count: 9,
          description: "",
        }}
        profile={{
          name: "周野",
          type: "person",
          aliases: [],
          appearances: [
            { chapters: [0], description: "核心恐惧：被停职断了收入；说话节奏：短句克制" },
            { chapters: [3], description: "站在末班车厢过道里，手里攥着2011旧票根。" },
          ],
          abilities: [],
          relations: [],
          items: [
            { chapter: 1, item_name: "3 号备份卡", item_type: "证物", action: "留存第三排回放", description: "存入外套内袋" },
          ],
          experiences: [
            { chapter: 3, summary: "清点第一节车厢乘客并在宿舍收到2011旧票。", type: "经历", location: "末班车车厢" },
          ],
          stats: {},
        }}
        loading={false}
        onSelectPerson={vi.fn()}
        onOpenTimeline={vi.fn()}
        onOpenGraph={vi.fn()}
        onOpenItem={onOpenItem}
      />,
    )

    // Chapter 0 planning fields MUST NOT be lost when Chapter 3 appearance exists
    expect(screen.getByText("核心恐惧")).toBeInTheDocument()
    expect(screen.getByText("被停职断了收入")).toBeInTheDocument()
    expect(screen.getByText("说话节奏")).toBeInTheDocument()
    // Live Chapter 3 appearance + inline experience + item chip
    expect(screen.getByText("站在末班车厢过道里，手里攥着2011旧票根。")).toBeInTheDocument()
    expect(screen.getByText("清点第一节车厢乘客并在宿舍收到2011旧票。")).toBeInTheDocument()
    // Empty placeholder walls must stay absent
    expect(screen.queryByText(/尚无说话节奏/)).not.toBeInTheDocument()
    expect(screen.queryByText(/这份档案还没有写明人物在故事里的功能/)).not.toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: /3 号备份卡/ }))
    expect(onOpenItem).toHaveBeenCalledWith("3 号备份卡")
  })

  it("renders standalone RelationsHubPage with unlinked tray and stays in canvas with Side Inspector", async () => {
    const user = userEvent.setup()
    mockFetchGraphData.mockResolvedValue({
      analyzed_range: [1, 3],
      nodes: [
        { id: "周野", name: "周野", type: "person", chapter_count: 3, first_chapter: 1, org: "安检机房" },
        { id: "老崔", name: "老崔", type: "person", chapter_count: 2, first_chapter: 1, org: "安检机房" },
        { id: "灰衣人", name: "灰衣人", type: "person", chapter_count: 1, first_chapter: 1, org: "" },
      ],
      edges: [
        {
          source: "周野",
          target: "老崔",
          relation_type: "同事",
          all_types: ["同事", "前辈"],
          weight: 2,
          first_chapter: 1,
          chapters: [1, 2],
          category: "social",
          sample_evidence: "老崔弯腰凑向屏幕。",
        },
      ],
    })
    mockFetchPersons.mockResolvedValue({
      persons: [
        { name: "周野", role: "main", chapter_count: 3, aliases: [], first_chapter: 1, last_chapter: 3, relation_count: 1, foreshadow_count: 0, description: "值班调度员" },
      ],
    })
    mockFetchFactionsData.mockResolvedValue({ orgs: [], relations: [], members: {} })

    render(
      <MemoryRouter initialEntries={["/graph/191"]}>
        <Routes>
          <Route path="/graph/:novelId" element={<RelationsHubPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByText(/3 位人物 · 1 段连线/)).toBeInTheDocument())
    // Unlinked node tray renders isolated figure clearly instead of vanishing
    const unlinkedBtn = screen.getByRole("button", { name: "灰衣人" })
    expect(unlinkedBtn).toBeInTheDocument()

    await user.click(unlinkedBtn)
    await waitFor(() => expect(screen.getByRole("heading", { name: "灰衣人" })).toBeInTheDocument())
    expect(screen.getByText(/暂未抽出与其他人物的直接互动连线/)).toBeInTheDocument()
  })

  it("parses Encyclopedia semicolon attributes into structured pills and opens concepts in Side Peek drawer", async () => {
    const user = userEvent.setup()
    mockFetchEncyclopediaEntries.mockResolvedValue({
      entries: [
        {
          name: "周野",
          type: "person",
          category: "person",
          definition: "核心恐惧：停职断薪；说话节奏：短句反问",
          first_chapter: 1,
          last_chapter: 3,
          chapter_count: 3,
        },
        {
          name: "四号位空座规则",
          type: "concept",
          category: "世界观规则",
          definition: "末班车第三排第四座不得拍照记录",
          first_chapter: 3,
          last_chapter: 3,
          chapter_count: 1,
        },
      ],
    })
    mockListEntityOverrides.mockResolvedValue({ overrides: [] })
    mockFetchConceptDetail.mockResolvedValue({
      name: "四号位空座规则",
      category: "世界观规则",
      definition: "末班车第三排第四座不得拍照记录",
      first_chapter: 3,
      excerpts: [{ chapter: 3, text: "挡板玻璃上倒映着空座，唯有四号位始终空着。" }],
      related_concepts: [],
      related_entities: [],
    })

    render(
      <MemoryRouter initialEntries={["/encyclopedia/191"]}>
        <Routes>
          <Route path="/encyclopedia/:novelId" element={<EncyclopediaPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByRole("heading", { name: "世界百科" })).toBeInTheDocument())
    expect(screen.getByText("核心恐惧")).toBeInTheDocument()
    expect(screen.getByText("停职断薪")).toBeInTheDocument()

    await user.click(screen.getByText("四号位空座规则"))
    expect(await screen.findByRole("heading", { name: "四号位空座规则" })).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "查看完整档案" }))

    await waitFor(() => expect(mockFetchConceptDetail).toHaveBeenCalledWith("191", "四号位空座规则"))
    await waitFor(() => expect(screen.getByRole("dialog", { name: /概念与规则 · 四号位空座规则/ })).toBeInTheDocument())
    expect(screen.getByRole("dialog")).toHaveTextContent("挡板玻璃上倒映着空座，唯有四号位始终空着。")
  })

  it("hides duplicate skin/model header buttons when embedded inside main Sidebar shell", async () => {
    mockFetchNovel.mockResolvedValue({
      id: "191",
      title: "末班车第十三人",
      total_chapters: 3,
      total_words: 5826,
      analysis_progress: 1,
    })

    const { rerender } = render(
      <MemoryRouter initialEntries={["/persons/191"]}>
        <WorldActionsProvider
          embeddedInShell
          skin="light"
          onSkinChange={vi.fn()}
          onOpenApiKey={vi.fn()}
          onOpenChapter={vi.fn()}
          onGoBookshelf={vi.fn()}
        >
          <Routes>
            <Route path="/persons/:novelId" element={<AnalysisLayout />} />
          </Routes>
        </WorldActionsProvider>
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByText("末班车第十三人")).toBeInTheDocument())
    expect(screen.getByRole("button", { name: "书架" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /回到稿纸/ })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "模型设置" })).not.toBeInTheDocument()
    expect(screen.queryByLabelText("界面皮肤")).not.toBeInTheDocument()

    rerender(
      <MemoryRouter initialEntries={["/persons/191"]}>
        <WorldActionsProvider
          embeddedInShell={false}
          skin="light"
          onSkinChange={vi.fn()}
          onOpenApiKey={vi.fn()}
          onOpenChapter={vi.fn()}
          onGoBookshelf={vi.fn()}
        >
          <Routes>
            <Route path="/persons/:novelId" element={<AnalysisLayout />} />
          </Routes>
        </WorldActionsProvider>
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByRole("button", { name: "模型设置" })).toBeInTheDocument())
    expect(screen.getByLabelText("界面皮肤")).toBeInTheDocument()
  })

  it("opens chapter events in Side Peek drawer separating derived noise from plot events", async () => {
    const user = userEvent.setup()
    mockFetchForeshadowing.mockResolvedValue({ foreshadowing: [] })
    mockFetchLocationConflicts.mockResolvedValue({})
    mockFetchTimelineData.mockResolvedValue({
      analyzed_range: [1, 1],
      suggested_hidden_types: ["角色登场", "物品交接"],
      swimlanes: { 周野: ["ev1", "ev2", "ev3"] },
      events: [
        {
          id: "ev1",
          chapter: 1,
          summary: "灰衣人出现在周野宿舍门口，递给他一张2011年的车票",
          type: "其他",
          is_major: true,
          emotional_tone: "紧张",
          location: "宿舍门口",
          participants: ["灰衣人", "周野"],
          evidence: "老崔说去年冬夜也多出过一个穿灰大衣的人。",
        },
        {
          id: "ev2",
          chapter: 1,
          summary: "周野 首次登场",
          type: "角色登场",
          participants: ["周野"],
        },
        {
          id: "ev3",
          chapter: 1,
          summary: "周野 获得 备份卡",
          type: "物品交接",
          participants: ["周野"],
        },
      ],
    })

    render(
      <MemoryRouter initialEntries={["/foreshadowing/191"]}>
        <Routes>
          <Route path="/foreshadowing/:novelId" element={<PlotHubPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const chapterBtn = await screen.findByRole("button", { name: /第一回/ })
    expect(chapterBtn.textContent).toContain("1 条剧情")
    await user.click(chapterBtn)

    await waitFor(() => expect(screen.getByRole("dialog", { name: /第一回 · 本章事件/ })).toBeInTheDocument())
    // Primary plot event + evidence quote rendered; empty "其他" literal hidden
    expect(screen.getByText("1 条剧情事件 · 含 2 条登场/物品变动")).toBeInTheDocument()
    expect(screen.getByText(/老崔说去年冬夜也多出过一个穿灰大衣的人/)).toBeInTheDocument()
    expect(screen.queryByText("其他")).not.toBeInTheDocument()
    // Derived records collapsed by default behind toggle, zero duplicate footer 关闭 button
    expect(screen.getAllByRole("button", { name: "关闭" })).toHaveLength(1)
    const derivedToggle = screen.getByRole("button", { name: /角色登场与物品变动（2 条）/ })
    expect(derivedToggle).toHaveAttribute("aria-expanded", "false")
    await user.click(derivedToggle)
    expect(screen.getByText("周野 获得 备份卡")).toBeInTheDocument()
  })
})

it('keeps the selected source and paid-off filters consistent between the two plot views', async () => {
  const user = userEvent.setup()
  mockFetchForeshadowing.mockResolvedValue({foreshadowing:[
    {name:'落款',content:'谁写的信',first_chapter:1,last_chapter:1,status:'pending',related:[],chapter_count:1},
    {name:'去向',content:'丢失的信',first_chapter:1,last_chapter:3,status:'paid_off',related:[],chapter_count:2,
     trail:[{kind:'planted',chapter:1,quote:'信封空了',summary:''},{kind:'paid_off',chapter:3,quote:'原件在保管箱里',summary:'找回原件'}]},
  ]})
  mockFetchLocationConflicts.mockResolvedValue({})
  mockFetchTimelineData.mockResolvedValue({events:[]})
  render(<MemoryRouter initialEntries={['/foreshadowing/191']}><Routes><Route path="/foreshadowing/:novelId" element={<PlotHubPage/>}/></Routes></MemoryRouter>)
  await user.click(await screen.findByRole('button',{name:'已回收 1'}))
  expect(screen.queryByRole('heading',{name:'落款'})).not.toBeInTheDocument()
  await user.click(screen.getByRole('button',{name:'去向 · 第 3 章 · 回收'}))
  expect(screen.getByText(/原件在保管箱里/)).toBeInTheDocument()
  await user.click(screen.getByRole('button',{name:'查看整条线索'}))
  expect(screen.getByRole('button',{name:'查看第 3 章大纲'})).toBeInTheDocument()
  expect(screen.queryByText('泳道时间线')).not.toBeInTheDocument()
  expect(screen.queryByText('伏笔山脉')).not.toBeInTheDocument()
})
