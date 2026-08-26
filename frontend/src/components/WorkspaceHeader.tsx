/**
 * 写作工作台顶栏 —— 书案「案头牌」。
 * 职责：
 * - 显示退出按钮、书名（衬线大字）、作品元数据小签
 * - 写作页才显示皮肤切换菜单
 * - 导出当前作品 + 显示当前章节 / 总章节数
 *
 * 状态全部由父组件传入（本组件只渲染、不持久化任何 state）。
 */
import { useState } from 'react';
import { Check, Download, LogOut, Palette, Lock, X, Map, Activity } from 'lucide-react';
import { toast } from 'sonner';
import { exportStory, type Chapter, type Story } from '../api';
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
  view: 'home' | 'write' | 'editor';
  onGoHome: () => void;
  /** 打开世界观（作品分析） */
  onOpenWorld: () => void;
  /** 跳转到指定章号（蓝图时间线用） */
  onGoChapter?: (chapterNumber: number) => void;
  // 皮肤
  skin: Skin;
  onSkinChange: (skin: Skin) => void;
  skinMenuOpen: boolean;
  onToggleSkinMenu: (open: boolean) => void;
}

export default function WorkspaceHeader({
  isMobile,
  story,
  currentChapter,
  chaptersCount,
  view,
  onGoHome,
  onOpenWorld,
  onGoChapter,
  skin,
  onSkinChange,
  skinMenuOpen,
  onToggleSkinMenu,
}: Props) {
  const metaPills = buildMetaPills(story);
  // 文风详情弹窗（点击「文风已锁定」标签打开）
  const [styleOpen, setStyleOpen] = useState(false);
  const [styleDetail, setStyleDetail] = useState<StyleConstraint | null>(null);
  const [styleLoading, setStyleLoading] = useState(false);

  // 创作蓝图弹窗（顶栏「蓝图」入口：完整蓝图 + 字数调整 + 进世界观）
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

  const handleExport = async () => {
    if (!story) return;
    try {
      await exportStory(story);
      toast.success('导出已开始下载');
    } catch (err: unknown) {
      toast.error('导出失败', { description: err instanceof Error ? err.message : '未知错误' });
    }
  };

  return (
    <header className="wp2-topbar relative z-10 shrink-0">
      <button
        onClick={onGoHome}
        className="wp2-exit shrink-0"
        title="退出到首页"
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

      {story?.has_style_constraint && (
        <button
          onClick={() => void openStyleDetail()}
          className="wp2-slip g inline-flex items-center gap-1 transition hover:brightness-95"
          title="查看已锁定的文风详情"
        >
          <Lock size={10} />
          文风已锁定
        </button>
      )}

      <div className="wp2-topbar-r">
        {view === 'write' && (
          <button
            onClick={() => setBlueprintOpen(true)}
            className="wp2-ghost"
            title="创作蓝图：篇纲/伏笔账本/进度/纪律"
          >
            <Map size={13} />
            {!isMobile && '蓝图'}
          </button>
        )}
        {view === 'write' && (
          <button
            onClick={() => setHealthOpen(true)}
            className="wp2-ghost"
            title="作品体检：伏笔埋收/角色消失/字数异常/章节缺口"
          >
            <Activity size={13} />
            {!isMobile && '体检'}
          </button>
        )}
        {view === 'write' && (
          <div className="relative">
            <button
              onClick={() => onToggleSkinMenu(!skinMenuOpen)}
              className="wp2-ghost"
              title="切换皮肤"
            >
              <Palette size={13} />
              {!isMobile && '皮肤'}
            </button>
            {skinMenuOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => onToggleSkinMenu(false)} />
                <div className="wp2-skin-menu">
                  {SKIN_OPTIONS.map((opt) => {
                    const active = skin === opt.value;
                    return (
                      <button
                        key={opt.value}
                        onClick={() => {
                          onSkinChange(opt.value as Skin);
                          onToggleSkinMenu(false);
                        }}
                        className={`wp2-skin-item ${active ? 'on' : ''}`}
                      >
                        <span className="flex items-center gap-2">
                          <span
                            className="w-4 h-4 rounded-md border border-stone-200"
                            style={{ background: opt.preview }}
                          />
                          {opt.label}
                        </span>
                        {active && <Check size={12} />}
                      </button>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        )}

        <button
          onClick={handleExport}
          disabled={!story}
          className="wp2-cta"
          title="把当前作品打包导出 zip"
        >
          <Download size={13} />
          {!isMobile && '导出'}
        </button>

        <span className="wp2-chap-pill">
          第 {currentChapter?.chapter_number ?? '–'} / {chaptersCount} 章
        </span>
      </div>

      {/* 文风详情弹窗 */}
      {styleOpen && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/30 backdrop-blur-[2px]"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setStyleOpen(false);
          }}
        >
          <div className="animate-message-in w-full max-w-md rounded-xl border border-stone-200 bg-white p-5 shadow-2xl">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Lock size={14} className="text-emerald-600" />
                <h3 className="font-display text-sm font-bold text-stone-800">已锁定的文风</h3>
              </div>
              <button onClick={() => setStyleOpen(false)} className="rounded-lg p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700">
                <X size={14} />
              </button>
            </div>
            <div className="mt-3 max-h-[50vh] space-y-3 overflow-y-auto">
              {styleLoading ? (
                <p className="py-6 text-center text-xs text-stone-400">加载中…</p>
              ) : !styleDetail ? (
                <p className="py-6 text-center text-xs text-stone-400">加载失败，请重试</p>
              ) : (
                <>
                  {styleDetail.tone && (
                    <div className="rounded-lg border border-stone-100 bg-stone-50 p-3">
                      <div className="mb-1 text-[11px] font-semibold text-stone-500">文风基调</div>
                      <div className="text-[12px] leading-5 text-stone-700">{styleDetail.tone}</div>
                    </div>
                  )}
                  {styleDetail.style_profile?.recipe && (
                    <div className="rounded-lg border border-emerald-100 bg-emerald-50/50 p-3">
                      <div className="mb-1 text-[11px] font-semibold text-emerald-700">文风配方（来自你的样章）</div>
                      <div className="whitespace-pre-wrap text-[12px] leading-5 text-stone-600">{styleDetail.style_profile.recipe}</div>
                    </div>
                  )}
                  {!styleDetail.tone && !styleDetail.style_profile?.recipe && (
                    <p className="py-4 text-center text-xs text-stone-400">还没有文风内容</p>
                  )}
                </>
              )}
            </div>
            <div className="mt-4 flex justify-end">
              <button onClick={() => setStyleOpen(false)} className="ghost-button px-3.5 py-1.5 text-xs">关闭</button>
            </div>
          </div>
        </div>
      )}

      {/* 创作蓝图弹窗 */}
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

      {/* 作品体检弹窗 */}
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
