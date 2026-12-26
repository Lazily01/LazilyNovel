import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { BookOpenText } from 'lucide-react';
import Sidebar, { type SidebarKey } from './components/Sidebar';
import HomeV2 from './components/home/v2/HomeV2';
import WritePage from './components/WritePage';
import WriteHubPage from './components/WriteHubPage';
import LabPage from './components/LabPage';
import AnalysisBookshelf from './analysis/pages/AnalysisBookshelf';
import VolumeChapterTree from './components/VolumeChapterTree';
import ConfirmDialog from './components/ConfirmDialog';
import UserMenu from './components/UserMenu';
import ApiKeySettingsModal from './components/ApiKeySettingsModal';
import WorkspaceHeader from './components/WorkspaceHeader';
import FactExtractionBanner from './components/shared/FactExtractionBanner';
import { createNextChapter, listChapters } from './lib/api';
import { errorMessage } from './lib/errors';
import { LS_KEYS, lsGetString, lsRemove, lsSetJSON, lsSetString } from './lib/persist';
import { applyOutline } from './lib/api/chapters';
import { getStory } from './lib/api/stories';
import { useSkin } from './useSkin';
import { useIsMobile } from './hooks/useIsMobile';
import { getGraphStatus } from './lib/api/stories';
import {
  parseAnalysisStoryId,
  useStoryNavigation,
  type View,
} from './hooks/useStoryNavigation';
import { useChapterCRUD } from './hooks/useChapterCRUD';
import { useVolumeCRUD } from './hooks/useVolumeCRUD';
import { useConfirmDialog } from './hooks/useConfirmDialog';

const AnalysisDetail = lazy(() => import('./analysis/pages/AnalysisDetail'));

// 首屏体积：建书向导与市场扫榜都是「点进去才用」的重模块，按需加载。
// GenWizardModal 是具名导出，需手动映射成 default；MarketFlow 本身是默认导出。
import { GenWizardModal } from './components/homePage/GenWizardModal';
import { resetWizardPlanRun } from './components/homePage/genWizard/wizardPlanRun';
import MarketFlow from './components/market/MarketFlow';
import { getCreationProfile } from './components/homePage/genWizard/creationProfiles';
import {
  AUDIENCE_LABEL,
  PERSPECTIVE_LABEL,
  briefToWizardPrompt,
  lengthLabel,
  type InterviewBrief,
} from './lib/plan/interviewBrief';
import { shouldWaitForPlanning } from './lib/plan/autoWrite';

/** 加载占位（首屏 loading 与懒加载 Suspense 共用同一套「翻开手稿」风格） */
function LoadingVeil({ embedded = false }: { embedded?: boolean }) {
  return (
    <div className={`${embedded ? 'flex-1 h-full' : 'h-screen'} flex items-center justify-center text-stone-500`}>
      <div className="flex flex-col items-center gap-3 animate-float-y">
        <div className="w-16 h-16 rounded-[1.35rem] bookmark-button flex items-center justify-center">
          <BookOpenText size={28} className="text-white" />
        </div>
        <span className="text-sm text-[#8a7059]">正在翻开你的手稿…</span>
      </div>
    </div>
  );
}

function App() {
  const isMobile = useIsMobile();
  const location = useLocation();
  const routerNavigate = useNavigate();

  const nav = useStoryNavigation();
  const analysisStoryId = parseAnalysisStoryId(location.pathname);
  const openStoryChapter = useCallback((storyId: number, chapterNumber?: number) => {
    if (nav.story?.id === storyId) {
      if (chapterNumber != null && chapterNumber > 0) {
        nav.selectChapterNumber(chapterNumber);
        routerNavigate(`/story/${storyId}?chapter=${chapterNumber}`);
      } else {
        const ch = nav.currentChapter?.chapter_number;
        routerNavigate(ch ? `/story/${storyId}?chapter=${ch}` : `/story/${storyId}`);
      }
      return;
    }
    routerNavigate(
      chapterNumber != null && chapterNumber > 0
        ? `/story/${storyId}?chapter=${chapterNumber}`
        : `/story/${storyId}`,
    );
  }, [nav.story?.id, nav.currentChapter?.chapter_number, nav.selectChapterNumber, routerNavigate]);
  const [skin, setSkin] = useSkin(true);
  const [skinMenuOpen, setSkinMenuOpen] = useState(false);
  const { confirm, setConfirm, clearConfirm } = useConfirmDialog();
  const [chapterNavOpen, setChapterNavOpen] = useState(true);
  const [apiKeyModalOpen, setApiKeyModalOpen] = useState(false);
  // 已同步到图谱的章节号（用于章节目录标识）
  const [syncedChapters, setSyncedChapters] = useState<Set<number> | undefined>(undefined);

  // 拉取图谱同步状态（章节「已记忆」标识）
  const storyId = nav.story?.id;
  useEffect(() => {
    if (!storyId) {
      setSyncedChapters(undefined);
      return;
    }
    let cancelled = false;
    getGraphStatus(storyId)
      .then((s) => {
        if (!cancelled) setSyncedChapters(new Set(s.synced_chapter_numbers ?? []));
      })
      .catch(() => {
        if (!cancelled) setSyncedChapters(undefined);
      });
    return () => {
      cancelled = true;
    };
  }, [storyId]);

  const ch = useChapterCRUD({
    story: nav.story,
    chapters: nav.chapters,
    volumes: nav.volumes,
    currentIdx: nav.currentIdx,
    currentChapter: nav.currentChapter,
    setChapters: nav.setChapters,
    setCurrentIdx: nav.setCurrentIdx,
    setConfirm,
  });

  // 写作页专注模式（提升到此：顶栏按钮 + 写作页共用），偏好持久化
  const [writeFocus, setWriteFocus] = useState(() => lsGetString(LS_KEYS.focusMode) === '1');
  const toggleWriteFocus = useCallback(() => {
    setWriteFocus((v) => {
      const next = !v;
      lsSetString(LS_KEYS.focusMode, next ? '1' : '0');
      return next;
    });
  }, []);
  useEffect(() => {
    if (!writeFocus) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') toggleWriteFocus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [writeFocus, toggleWriteFocus]);

  // 目录面板查找替换落库后：刷新章节列表；若改到了正在编辑的章，重载编辑器
  const [editorReloadSignal, setEditorReloadSignal] = useState(0);
  const handleReplaceApplied = useCallback(async (touchedChapterIds: number[]) => {
    if (!nav.story) return;
    try {
      const chs = await listChapters(nav.story.id);
      nav.setChapters(chs);
    } catch {
      /* 刷新失败不阻塞替换主流程 */
    }
    if (touchedChapterIds.includes(nav.currentChapter?.id ?? -1)) {
      setEditorReloadSignal((k) => k + 1);
    }
  }, [nav]);

  const vol = useVolumeCRUD({
    story: nav.story,
    volumes: nav.volumes,
    setVolumes: nav.setVolumes,
    setChapters: nav.setChapters,
    setConfirm,
  });

  // ─── 章节导航 UI 组件 ───────────────────────────
  const chapterNav = (
    <VolumeChapterTree
      storyId={nav.story?.id ?? 0}
      volumes={nav.volumes}
      chapters={nav.chapters}
      unit={nav.story?.length_type === 'script' ? '集' : '章'}
      currentChapterId={nav.currentChapter?.id ?? null}
      collapsed={!chapterNavOpen}
      onToggleCollapse={() => setChapterNavOpen((v) => !v)}
      syncedChapters={syncedChapters}
      onPickChapter={(chapter) => {
        const idx = nav.chapters.findIndex((c) => c.id === chapter.id);
        if (idx >= 0) nav.setCurrentIdx(idx);
      }}
      onCreateVolume={vol.handleCreateVolume}
      onRenameVolume={vol.handleRenameVolume}
      onDeleteVolume={vol.handleDeleteVolume}
      onReorderVolumes={vol.handleReorderVolumes}
      onReorderChapters={ch.handleReorderChapters}
      onCreateChapter={ch.handleCreateChapterInVolume}
      onRenameChapter={ch.handleRenameChapter}
      onDeleteChapter={ch.handleDeleteChapterFromTree}
      onReplaceApplied={handleReplaceApplied}
      onChapterRepaired={(chapterId) => void handleReplaceApplied([chapterId])}
      creating={ch.creatingChapter}
    />
  );

  const confirmDialogNode = confirm ? (
    <ConfirmDialog
      open
      title={confirm.title}
      message={confirm.message}
      confirmText={confirm.confirmText}
      danger={confirm.danger}
      onConfirm={confirm.onConfirm}
      onCancel={clearConfirm}
    />
  ) : null;

  // 侧边栏导航统一映射
  const navigate = useCallback((key: SidebarKey) => {
    if (key === 'home') nav.setView('home');
    else if (key === 'write') nav.setView('write-hub');
    else if (key === 'market') nav.setView('market');
    else if (key === 'world') nav.setView('analysis');
    else if (key === 'lab') nav.setView('lab');
  }, [nav]);

  // AI 写作：向导弹窗（说需求→看概要→确认）→ 落地真实作品 → 进入写作页
  type WizardOutline = import('./components/homePage/GenWizardModal').WizardOutline;
  type WizardScriptOutline = import('./components/homePage/GenWizardModal').WizardScriptOutline;
  const [genWizard, setGenWizard] = useState<{
    prompt: string;
    genre: string;
    audience: string;
    length: string;
    /** 扫榜候选预填：书名/主角/金手指 */
    bookTitle?: string;
    protagonist?: string;
    goldenFinger?: string;
    /** 市场拆解参考（爽感骨架+避坑），生成全书规划时注入 */
    marketContext?: string;
    /** 扫榜候选云存档 id：建书成功后标记 created */
    marketDraftId?: number | null;
    /** 同一次任务从后台返回时恢复草稿，市场预填首次进入仍优先。 */
    resumeDraft?: boolean;
    /** 访谈四项素材：随规划 payload 一起作为硬约束 */
    interview?: Record<string, string>;
    openingHook?: string;
    viewpoint?: string;
    wordCount?: number;
    totalChapters?: number;
    platform?: string;
    autoStart?: boolean;
  } | null>(null);

  // 关闭向导前记住配置：生成中关掉弹窗后，toast 的「回到进度」靠它原样重开
  const lastWizardRef = useRef<{ prompt: string; genre: string; audience: string; length: string;
    bookTitle?: string; protagonist?: string; goldenFinger?: string;
    marketContext?: string; marketDraftId?: number | null; resumeDraft?: boolean;
    interview?: Record<string, string>; openingHook?: string; viewpoint?: string;
    wordCount?: number; totalChapters?: number; platform?: string; autoStart?: boolean } | null>(null);

  const handleOutlineConfirm = async (
    outline: WizardOutline,
    materials: { dna: string; beats: string } | null,
    scriptOutline?: WizardScriptOutline,
    scriptStoryId?: number,
    meta?: {
      genre?: string;
      audience?: string;
      length?: string;
      prompt?: string;
      style_pack_id?: string;
      platform_pack_id?: string;
      platform?: string;
      word_count?: number;
      total_chapters?: number;
      perspective?: string;
      auto_write_chapters?: number;
      custom_style_constraint?: Record<string, unknown> | null;
    },
  ) => {
    const w = genWizard;
    if (!w) return;
    // 表单里选的值优先：genWizard 是弹窗打开时的快照（只有一句话 prompt），
    // 读者/题材/篇幅都靠 meta 带出来（否则后端落「其他 / 全频」，见 onConfirm 注释）。
    const genre = meta?.genre || w.genre;
    const audience = meta?.audience || w.audience;
    const length = meta?.length || w.length;
    // 短剧：作品在向导里已秒建（createScript），骨架已落盘——直接进入写作页并驱动写第1集
    if (length === '短剧' || scriptOutline) {
      if (scriptStoryId == null) return;
      setGenWizard(null);
      resetWizardPlanRun();
      const story = await getStory(scriptStoryId);
      lsSetJSON(LS_KEYS.pendingChatGen, {
        storyId: scriptStoryId,
        message: '请写第1集剧本正文',   // 与小说同口径：只说想要什么，不指挥模型调哪个工具
      });
      await nav.enterStory(story, 1);
      return;
    }
    // 创建作品（创作材料已在向导里生成预览过，直接提交，不重复生成）
    const loadingId = toast.loading('正在创建作品…');
    // 书一旦落库就记下来：后续步骤万一失败，用户至少要知道「书已经建好了」，
    // 否则他会以为失败并重试，白白多出一本重复的书。
    let createdId: number | null = null;
    try {
      // 建书来源快照 id：可能是「一句话」的，也可能是「扫榜经向导」的。
      // 两者都随请求传给后端，由后端在建书成功后**同事务**标记为 created。
      // 此前是前端拿到 story_id 后再发一次 PATCH，依赖 localStorage 记住这个 id ——
      // 一旦丢失（清缓存/换标签页/刷新），建书照常成功但快照永远卡在 pending。
      const wizardDraftId = lsGetString(LS_KEYS.genWizardDraftId);
      const draftId = wizardDraftId ? Number(wizardDraftId) : (w.marketDraftId ?? null);
      const autoWriteCount = Math.min(5, Math.max(0, meta?.auto_write_chapters ?? 1));

      const res = await applyOutline({
        title: outline.title,
        style_note: outline.style_note,
        // 文风包/视角：向导选了才带；没带则后端按 style_note 反查包、视角落 third。
        style_pack_id: meta?.style_pack_id || undefined,
        platform_pack_id: meta?.platform_pack_id || undefined,
        perspective: meta?.perspective || undefined,
        premise: outline.premise,
        genre,
        audience,
        length,
        outline: outline.outline,
        bible: outline.bible ?? {},
        total_chapters: meta?.total_chapters || undefined,
        word_count: meta?.word_count || undefined,
        dna: materials?.dna ?? '',
        beats: materials?.beats ?? '',
        author_prompt: meta?.prompt || w.prompt,
        draft_id: draftId,
        auto_write_chapters: autoWriteCount,
        custom_style_constraint: meta?.custom_style_constraint ?? undefined,
      });
      createdId = res.story_id;
      const story = await getStory(createdId);
      // 快照状态已由后端标记，这里只清理本地痕迹
      if (wizardDraftId) lsRemove(LS_KEYS.genWizardDraftId);
      // 本地向导草稿也一并清掉：书已建成，草稿使命结束。
      // 不清的话下次打开向导会误恢复这次的旧表单/旧规划（用户会以为在改新书）。
      lsRemove(LS_KEYS.genWizardDraft);
      toast.dismiss(loadingId);
      // 到这里才关弹窗：用户点完立刻关窗 + 只剩一个飘走的 toast，
      // 等待全程没有任何界面承载，才会觉得「点了没反应」。
      setGenWizard(null);
      resetWizardPlanRun();
      // 作品落库与后台规划是两件事。任务登记失败时绝不能在空规划上直接自动写章；
      // 也不能把已建成的书显示为“建书失败”，诱使作者重复创建。
      const planningTrackable = res.planning_status === 'pending' && !!res.planning_task_id;
      // 规划里已经有第 1 章章纲：首章不需要等后台蓝图/补全跑完。
      // 此前把 planningTaskId 交给写作页，蓝图慢时会一直卡在「正在生成蓝图」。
      const needWaitPlanning = shouldWaitForPlanning(
        res.planning_status,
        res.planning_task_id,
        outline,
      );
      if (autoWriteCount > 0 && res.batch_write_task_id) {
        lsSetJSON(LS_KEYS.pendingBatchWrite, {
          storyId: createdId,
          taskId: res.batch_write_task_id,
          count: autoWriteCount,
        });
      } else if (autoWriteCount > 0 && (res.planning_status === 'completed' || planningTrackable)) {
        lsSetJSON(LS_KEYS.pendingChatGen, {
          storyId: createdId,
          message: autoWriteCount > 1
            ? `请连续写${autoWriteCount}章正文`
            : '请写第1章正文',
          ...(needWaitPlanning ? { planningTaskId: res.planning_task_id } : {}),
        });
      } else if (autoWriteCount === 0 && planningTrackable) {
        lsSetJSON(LS_KEYS.pendingPlanning, {
          storyId: createdId,
          planningTaskId: res.planning_task_id,
        });
      }
      await nav.enterStory(story, 1);
      if (res.planning_status === 'failed' || (res.planning_status === 'pending' && !res.planning_task_id)) {
        toast.error(`《${story.title}》已经建好，但自动规划未启动`, {
          description: '作品已保存在书架；规划任务未能启动或追踪，请先检查创作大纲，再让懒懒写正文。',
          duration: 10000,
        });
      }
    } catch (err) {
      toast.dismiss(loadingId);
      const detail = err instanceof Error ? err.message : String(err);
      if (createdId != null) {
        // 部分成功：书已经落库了。绝不能报「创建失败」——那会让用户重试出一本重复的书。
        setGenWizard(null);
        resetWizardPlanRun();
        lsRemove(LS_KEYS.genWizardDraft);
        toast.error(`《${outline.title || '这本书'}》已经建好了，只是没能自动打开写作页`, {
          description: '它已经在你的书架里，点开就能继续写。',
          duration: 10000,
          action: {
            label: '打开这本书',
            onClick: () => {
              void getStory(createdId as number).then((s) => nav.enterStory(s, 1));
            },
          },
        });
      } else {
        // 真正没建成：弹窗留在原地，用户可改参数或直接再点一次
        toast.error('创建失败', { description: detail, duration: 8000 });
      }
    }
  };

  // 建书访谈收集完：不建书，直接把已选设定 + 四项素材交给一句话写书的规划弹窗。
  const launchInterviewPlan = useCallback((brief: InterviewBrief) => {
    const profile = getCreationProfile(lengthLabel(brief.lengthType));
    setGenWizard({
      prompt: briefToWizardPrompt(brief),
      genre: brief.genre,
      audience: AUDIENCE_LABEL[brief.audience],
      length: profile.label,
      bookTitle: brief.title,
      protagonist: brief.interview.protagonist || '',
      interview: brief.interview,
      openingHook: brief.interview.opening_hook || '',
      viewpoint: PERSPECTIVE_LABEL[brief.perspective],
      wordCount: profile.defaultWords,
      totalChapters: profile.defaultChapters,
      resumeDraft: false,
      autoStart: brief.autoStart ?? true,
    });
  }, []);

  // 向导弹窗节点：首页 / 原稿房 / 市场三个入口共用同一份配置。
  // 组件已改懒加载，chunk 到达前 fallback 用 null（弹窗本身就是覆盖层，不占位更自然）
  const genWizardNode = genWizard ? (
    <GenWizardModal
        open
        initialPrompt={genWizard.prompt}
        genre={genWizard.genre}
        audience={genWizard.audience}
        length={genWizard.length}
        initialExtras={
          // 只有真带预填值（扫榜候选入口）时才传对象：弹窗用它判断「本次以预填为准、
          // 不恢复旧草稿」，而对象字面量恒为真值——之前无条件传，
          // 等于把草稿恢复整条路径永久跳过，未确认的规划再也找不回来。
          genWizard.bookTitle || genWizard.protagonist || genWizard.goldenFinger || genWizard.interview || genWizard.platform
            ? {
                bookTitle: genWizard.bookTitle,
                protagonist: genWizard.protagonist,
                goldenFinger: genWizard.goldenFinger,
                viewpoint: genWizard.viewpoint,
                wordCount: genWizard.wordCount,
                totalChapters: genWizard.totalChapters,
                platform: genWizard.platform,
                interview: genWizard.interview,
                openingHook: genWizard.openingHook,
                fromInterview: genWizard.interview !== undefined,
                autoWriteCount: genWizard.interview !== undefined ? 1 : undefined,
              }
            : undefined
        }
        marketContext={genWizard.marketContext}
        resumeDraft={genWizard.resumeDraft}
        autoStart={genWizard.autoStart}
        onClose={() => {
          lastWizardRef.current = { ...genWizard, resumeDraft: true };
          setGenWizard(null);
        }}
        onReopen={() => setGenWizard(lastWizardRef.current)}
        onConfirm={handleOutlineConfirm}
    />
  ) : null;

  // 统一外壳：主导航 Sidebar 只渲染一次，切换视图不再重建/闪动
  const shell = (node: React.ReactNode) => (
    <div className="h-screen flex flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar
        active={({
          home: 'home',
          'write-hub': 'write',
          write: 'write',
          market: 'market',
          analysis: 'world',
          'analysis-detail': 'world',
          lab: 'lab',
        } satisfies Record<View, SidebarKey>)[nav.view]}
        onChange={navigate}
        onOpenApiKey={() => setApiKeyModalOpen(true)}
        skin={skin}
        onSkinChange={setSkin}
      />
      {node}
    </div>
  );

  // ─── Loading ──────────────────────────────────────
  if (nav.loading) {
    return <LoadingVeil />;
  }

  // ─── Home ─────────────────────────────────────────
  if (nav.view === 'home') {
    return shell(
      <>
        <HomeV2
          onSelectStory={nav.enterStory}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenWorld={(storyId, tab) => nav.enterAnalysisDetail(storyId, tab)}
          onOpenGenWrite={(p) => {
            if (!p.resumeDraft) resetWizardPlanRun();
            setGenWizard(p);
          }}
          onPlanFromInterview={launchInterviewPlan}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
        {genWizardNode}
      </>
    );
  }

  // ─── Write hub：写作（长篇 / 短篇 / AI 写作） ──
  if (nav.view === 'write-hub') {
    return shell(
      <>
        <WriteHubPage
          onSelectStory={nav.enterStory}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenWorld={(storyId, tab) => nav.enterAnalysisDetail(storyId, tab)}
          onOpenGenWrite={(p) => {
            if (!p.resumeDraft) resetWizardPlanRun();
            setGenWizard(p);
          }}
          onPlanFromInterview={launchInterviewPlan}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
        {genWizardNode}
      </>
    );
  }

  // ─── Lab：实验室（漫画 / 有声书 / 短剧 + 世界观实验） ──
  if (nav.view === 'lab') {
    return shell(
      <>
        <LabPage
          onOpenApiKey={() => setApiKeyModalOpen(true)}
          onNavigate={navigate}
          onOpenWorldExp={(storyId, tab) => nav.enterAnalysisDetail(storyId, tab)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Market：市场扫榜（扫榜 → 拆解 → 候选拍板 → 预填一句话向导走统一规划管线） ──
  if (nav.view === 'market') {
    return shell(
      <>
        <MarketFlow
            onOpenApiKey={() => setApiKeyModalOpen(true)}
            onNavigate={navigate}
            onBuilt={async (storyId) => {
              const story = await getStory(storyId);
              await nav.enterStory(story, 1);
            }}
          />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
        {genWizardNode}
      </>
    );
  }

  // ─── Analysis：作品分析（书架 + 详情，嵌在主应用壳里）──
  if (nav.view === 'analysis') {
    return shell(
      <>
        <AnalysisBookshelf
          onNavigate={navigate}
          onOpenStory={(storyId) => nav.enterAnalysisDetail(storyId)}
          onOpenApiKey={() => setApiKeyModalOpen(true)}
        />
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>
    );
  }

  // ─── Analysis detail：单作品世界观与设定集（嵌在主应用 Sidebar 壳右侧卡片区）──
  if (nav.view === 'analysis-detail' && analysisStoryId != null) {
    const lastChapter =
      nav.story?.id === analysisStoryId
        ? (nav.currentChapter?.chapter_number ?? null)
        : null;
    return shell(
      <>
        <div className="flex-1 min-w-0 min-h-0 flex flex-col relative">
          <FactExtractionBanner storyId={analysisStoryId} embedded />
          <main className="flex-1 min-w-0 min-h-0 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] shadow-sm flex flex-col overflow-hidden">
            <Suspense fallback={<LoadingVeil embedded />}>
              <AnalysisDetail
                key={analysisStoryId}
                storyId={analysisStoryId}
                onOpenApiKey={() => setApiKeyModalOpen(true)}
                onOpenChapter={openStoryChapter}
                onGoBookshelf={() => routerNavigate('/world')}
                skin={skin}
                onSkinChange={setSkin}
                lastChapter={lastChapter}
                embeddedInShell
              />
            </Suspense>
          </main>
        </div>
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </>,
    );
  }

  // ─── Write view ───────────────────────────────────
  if (nav.view === 'write' && nav.story && nav.currentChapter) {
    return (
      <div className="h-screen flex flex-col text-stone-800 bg-[var(--c-bg)] relative">
        <WorkspaceHeader
          isMobile={isMobile}
          story={nav.story}
          currentChapter={nav.currentChapter}
          chaptersCount={nav.chapters.length}
          unit={nav.story.length_type === 'script' ? '集' : '章'}
          view={nav.view}
          onGoHome={nav.goHome}
          onOpenWorld={() => nav.story && nav.enterAnalysisDetail(nav.story.id)}
          onGoChapter={(num) => {
            const ch = nav.chapters.find((c) => c.chapter_number === num);
            if (ch) {
              nav.selectChapterById(ch.id);
            } else if (nav.story && num === Math.max(0, ...nav.chapters.map(c => c.chapter_number)) + 1) {
              const storyId = nav.story.id;
              void createNextChapter(storyId, nav.volumes.at(-1)?.id).then(created => {
                if (window.location.pathname !== '/story/' + storyId) return;
                nav.selectChapterById(created.id);
                nav.setChapters(prev => prev.some(c => c.id === created.id) ? prev : [...prev, created]);
              }).catch(err => toast.error('新建章节失败', { description: errorMessage(err) }));
            } else {
              toast.info('请先按顺序创建前面的章节');
            }
          }}
          skin={skin}
          onSkinChange={setSkin}
          skinMenuOpen={skinMenuOpen}
          onToggleSkinMenu={setSkinMenuOpen}
          focus={writeFocus}
          onToggleFocus={toggleWriteFocus}
        />
        <main className="flex-1 min-h-0">
          <WritePage
            story={nav.story}
            initialChapter={nav.currentChapter}
            chapterNav={chapterNav}
            chapters={nav.chapters}
            unit={nav.story?.length_type === 'script' ? '集' : '章'}
            focusMode={writeFocus}
            onCreateNextChapter={async () => {
              if (!nav.story) return null;
              try {
                const lastVol = nav.volumes[nav.volumes.length - 1];
                const newCh = await createNextChapter(nav.story.id, lastVol?.id);
                nav.selectChapterById(newCh.id);
                nav.setChapters((prev) => [...prev, newCh]);
                return newCh;
              } catch (err) {
                toast.error('新建章节失败', { description: errorMessage(err) });
                return null;
              }
            }}
            onCurrentChapterChange={(chapterId) => {
              nav.selectChapterById(chapterId);
            }}
            onDraftChange={(chapterId, html) => {
              nav.setChapters((prev) =>
                prev.map((c) => (c.id === chapterId ? { ...c, novel_content: html } : c)),
              );
            }}
            onTitleChange={(chapterId, title) => {
              nav.setChapters((prev) =>
                prev.map((c) => (c.id === chapterId ? { ...c, title } : c)),
              );
            }}
            onReorderChapters={ch.handleReorderChapters}
            onOpenApiKeySettings={() => setApiKeyModalOpen(true)}
            onGoToSettingsPage={() => nav.story && nav.enterAnalysisDetail(nav.story.id, 'analysis')}
            onOpenWorld={(tab) => nav.story && nav.enterAnalysisDetail(nav.story.id, tab)}
            reloadSignal={editorReloadSignal}
            onChaptersChanged={async (info) => {
              // AI 对话通过工具写入新章节后，重新拉取章节列表刷新目录
              if (!nav.story) return;
              try {
                const chs = await listChapters(nav.story.id);
                // 连写刚创建的章还不在旧目录中，首次刷新时按章号找到真实 ID。
                const target = info?.chapterId === 0 && info.action === 'fill'
                  ? chs.find((chapter) => chapter.chapter_number === info.chapterNumber)
                  : chs.find((chapter) => chapter.id === info?.chapterId);
                if (target) nav.selectChapterById(target.id);
                nav.setChapters(chs);
              } catch {
                /* 刷新失败不阻塞对话主流程 */
              }
            }}
          />
        </main>
        <ApiKeySettingsModal open={apiKeyModalOpen} onClose={() => setApiKeyModalOpen(false)} />
        {confirmDialogNode}
        <UserMenu />
      </div>
    );
  }

  // 未知 view 兜底回首页
  return (
    <div className="h-screen flex items-center justify-center text-stone-500">
      <button
        onClick={nav.goHome}
        className="px-4 py-2 rounded-lg bg-emerald-500 text-white text-sm hover:bg-emerald-600 transition"
      >
        返回工作台
      </button>
    </div>
  );
}

export default App;
