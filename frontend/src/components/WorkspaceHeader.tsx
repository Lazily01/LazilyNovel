/**
 * 写作工作台顶栏 —— 书案「案头牌」。
 * 职责：
 * - 显示退出按钮、书名（衬线大字）、作品元数据小签
 * - 写作页才显示皮肤切换菜单
 * - 导出当前作品 + 显示当前章节 / 总章节数
 *
 * 状态全部由父组件传入（本组件只渲染、不持久化任何 state）。
 */
import { useEffect, useState } from 'react';
import { DropdownMenu } from 'radix-ui';
import AppModal from './shared/AppModal';
import { Check, Focus, Globe2, LogOut, Palette, Lock, Map, Activity } from 'lucide-react';
import { type Chapter, type Story } from '../lib/api';
import { metaLabel } from '../storyMeta';
import { SKIN_OPTIONS, type Skin } from '../useSkin';
import { getStoryStyle, type StyleConstraint } from '../lib/api/styleSample';
import BlueprintModal from './writePage/BlueprintModal';
import HealthReportModal from './health/HealthReportModal';
import './health/health.css';

type PillKind = 'length' | 'perspective' | 'audience' | 'genre' | 'era';

/* 案头牌小签的墨色：每种元数据一枚歪斜彩签 */
const SLIP_KIND: Record<PillKind, string> = {
  length: 'g',
  perspective: 'b',
  audience: 'p',
  genre: 'a',
  era: 'r',
};

function buildMetaPills(story: Story | null): { label: string; kind: PillKind }[] {
  if (!story) return [];
  const pills: { label: string; kind: PillKind }[] = [];
  if (story.length_type) {
    pills.push({ label: metaLabel('length_type', story.length_type) || '长篇', kind: 'length' });
  }
  if (story.perspective) {
    pills.push({ label: metaLabel('perspective', story.perspective), kind: 'perspective' });
  }
  if (story.audience) {
    const label = metaLabel('audience', story.audience);
    if (label) pills.push({ label, kind: 'audience' });
  }
  if (story.genre) pills.push({ label: story.genre, kind: 'genre' });
  if (story.era) pills.push({ label: story.era, kind: 'era' });
  return pills;
}

interface Props {
  isMobile: boolean;
  story: Story | null;
  currentChapter: Chapter | null;
  chaptersCount: number;
  /** 章 / 集；短剧必须显示集，不能沿用小说单位。 */
  unit?: string;
  view: 'home' | 'write' | 'editor';
  onGoHome: () => void;
  /** 打开世界观（作品分析） */
  onOpenWorld: () => void;
  /** 跳转到指定章号（大纲时间线用） */
  onGoChapter?: (chapterNumber: number) => void;
  // 皮肤
  skin: Skin;
  onSkinChange: (skin: Skin) => void;
  skinMenuOpen: boolean;
  onToggleSkinMenu: (open: boolean) => void;
  /** 专注模式（顶栏按钮 + 写作页共用） */
  focus?: boolean;
  onToggleFocus?: () => void;
}

export default function WorkspaceHeader({
  isMobile,
  story,
  currentChapter,
  chaptersCount,
  unit = '章',
  view,
  onGoHome,
  onOpenWorld,
  onGoChapter,
  skin,
  onSkinChange,
  skinMenuOpen,
  onToggleSkinMenu,
  focus = false,
  onToggleFocus,
}: Props) {
  const metaPills = buildMetaPills(story);
  // 文风详情弹窗（点击「文风已锁定」标签打开）
  const [styleOpen, setStyleOpen] = useState(false);
  const [styleDetail, setStyleDetail] = useState<StyleConstraint | null>(null);
  const [styleLoading, setStyleLoading] = useState(false);

  // 顶部直接显示当前作品的基础文风，而不是笼统的“文风模板”。
  useEffect(() => {
    if (!story?.has_style_constraint) {
      setStyleDetail(null);
      return;
    }
    let cancelled = false;
    void getStoryStyle(story.id)
      .then((res) => { if (!cancelled) setStyleDetail(res.constraint); })
      .catch(() => { if (!cancelled) setStyleDetail(null); });
    return () => { cancelled = true; };
  }, [story?.id, story?.has_style_constraint]);

  // 写作页「采用此声线」后立即刷新顶栏文风显示（不改动 story 对象）。
  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ storyId?: number }>).detail;
      if (!story?.id || (detail?.storyId && detail.storyId !== story.id)) return;
      void getStoryStyle(story.id)
        .then((res) => setStyleDetail(res.constraint))
        .catch(() => { /* 刷新失败保留旧显示 */ });
    };
    window.addEventListener('lazilynovel:style-pack-changed', handler);
    return () => window.removeEventListener('lazilynovel:style-pack-changed', handler);
  }, [story?.id]);

  // 创作大纲弹窗（顶栏「大纲」入口：完整大纲 + 字数调整 + 进世界观）
  const [blueprintOpen, setBlueprintOpen] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);

  const openStyleDetail = async () => {
    if (!story) return;
    setStyleOpen(true);
    setStyleLoading(true);
    setStyleDetail(null);
    try {
      const res = await getStoryStyle(story.id);
      setStyleDetail(res.constraint);
    } catch {
      setStyleDetail(null);
    } finally {
      setStyleLoading(false);
    }
  };

  const handleFocus = () => {
    onToggleFocus?.();
  };

  return (
    <header className="wp2-topbar relative z-10 shrink-0">
      <button
        onClick={onGoHome}
        className="wp2-exit shrink-0"
        title="返回工作台"
      >
        <LogOut size={13} />
        {!isMobile && '退出'}
      </button>

      <span className="wp2-title shrink-0">
        {story?.title ?? '懒人写作'}
      </span>

      {metaPills.length > 0 && (
        <div className="wp2-slips">
          {metaPills.map((p, i) => (
            <span key={`${p.kind}-${i}`} className={`wp2-slip ${SLIP_KIND[p.kind]}`}>
              {p.label}
            </span>
          ))}
        </div>
      )}

      {(story?.has_style_constraint || Boolean(styleDetail?.tone)) && (
        <button
          onClick={() => void openStyleDetail()}
          className="wp2-slip g inline-flex items-center gap-1 transition hover:brightness-95"
          title="查看当前文风"
        >
          <Lock size={10} />
          {styleDetail?.tone || '文风'}
        </button>
      )}

      <div className="wp2-topbar-r">
        {view === 'write' && (
          <button
            onClick={() => setBlueprintOpen(true)}
            className="wp2-ghost"
            title="创作大纲：篇纲/伏笔账本/进度/纪律"
          >
            <Map size={13} />
            {!isMobile && '创作大纲'}
          </button>
        )}
        {view === 'write' && (
          <button
            onClick={() => setHealthOpen(true)}
            className="wp2-ghost"
            title="一致性检查：伏笔埋收/角色消失/字数异常/章节缺口"
          >
            <Activity size={13} />
            {!isMobile && '一致性检查'}
          </button>
        )}
        {view === 'write' && (
          <button
            onClick={onOpenWorld}
            className="wp2-ghost"
            title="进入当前作品世界观与设定集"
          >
            <Globe2 size={13} />
            {!isMobile && '世界观'}
          </button>
        )}
        {view === 'write' && (
          <DropdownMenu.Root open={skinMenuOpen} onOpenChange={onToggleSkinMenu} modal={false}>
            <DropdownMenu.Trigger asChild>
              <button className="wp2-ghost" title="切换皮肤" aria-label="切换皮肤">
                <Palette size={13} />{!isMobile && '皮肤'}
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="popup-skin-menu" align="end" sideOffset={8} aria-label="写作皮肤" aria-labelledby={undefined}>
                <DropdownMenu.RadioGroup value={skin} onValueChange={(value) => onSkinChange(value as Skin)}>
                  {SKIN_OPTIONS.map((opt) => (
                    <DropdownMenu.RadioItem key={opt.value} value={opt.value} className="popup-menu-item">
                      <span className="flex items-center gap-2"><span className="w-4 h-4 rounded-md border border-stone-200" style={{ background: opt.preview }} />{opt.label}</span>
                      <DropdownMenu.ItemIndicator><Check size={13} /></DropdownMenu.ItemIndicator>
                    </DropdownMenu.RadioItem>
                  ))}
                </DropdownMenu.RadioGroup>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        )}

        <button
          onClick={handleFocus}
          disabled={!onToggleFocus}
          className={focus ? 'wp2-cta on' : 'wp2-ghost'}
          title={focus ? '退出专注模式（只留纸面）' : '专注模式：隐藏目录与懒懒，只留纸面'}
        >
          <Focus size={13} />
          {!isMobile && (focus ? '退出专注' : '专注')}
        </button>

        <span className="wp2-chap-pill">
          第 {currentChapter?.chapter_number ?? '–'} / {chaptersCount} {unit}
        </span>
      </div>

      {/* 文风详情弹窗 */}
      {styleOpen && (
        <AppModal
          title="已锁定的文风"
          onClose={() => setStyleOpen(false)}
          size="sm"
          footer={(
            <button onClick={() => setStyleOpen(false)} className="ghost-button px-3.5 py-1.5 text-xs">
              关闭
            </button>
          )}
        >
          <div className="space-y-3">
            {styleLoading ? (
              <p className="py-6 text-center text-xs text-[var(--c-text-mute)]">加载中…</p>
            ) : !styleDetail ? (
              <p className="py-6 text-center text-xs text-[var(--c-text-mute)]">加载失败，请重试</p>
            ) : (
              <>
                {styleDetail.tone && (
                  <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-3">
                    <div className="mb-1 text-[11px] font-semibold text-[var(--c-text-soft)]">文风基调</div>
                    <div className="text-[12px] leading-5 text-[var(--c-text)]">{styleDetail.tone}</div>
                  </div>
                )}
                {styleDetail.style_profile?.recipe && (
                  <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-brand-faint)] p-3">
                    <div className="mb-1 text-[11px] font-semibold text-[var(--c-brand-hover)]">文风配方（来自你的样章）</div>
                    <div className="whitespace-pre-wrap text-[12px] leading-5 text-[var(--c-text-soft)]">{styleDetail.style_profile.recipe}</div>
                  </div>
                )}
                {!styleDetail.tone && !styleDetail.style_profile?.recipe && (
                  <p className="py-4 text-center text-xs text-[var(--c-text-mute)]">还没有文风内容</p>
                )}
              </>
            )}
          </div>
        </AppModal>
      )}

      {/* 创作大纲弹窗 */}
      {blueprintOpen && story && (
        <BlueprintModal
          open={blueprintOpen}
          storyId={story.id}
          chapterNumber={currentChapter?.chapter_number ?? null}
          onClose={() => setBlueprintOpen(false)}
          onOpenWorld={onOpenWorld}
          onGoChapter={onGoChapter}
        />
      )}

      {/* 一致性检查弹窗 */}
      {healthOpen && story && (
        <HealthReportModal
          open={healthOpen}
          storyId={story.id}
          onClose={() => setHealthOpen(false)}
        />
      )}
    </header>
  );
}
