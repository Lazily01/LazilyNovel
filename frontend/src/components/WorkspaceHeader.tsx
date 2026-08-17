/**
 * 写作工作台顶栏。
 * 职责：
 * - 显示退出按钮、书名、作品元数据胶囊
 * - 写作页才显示皮肤切换菜单
 * - 导出当前作品 + 显示当前章节 / 总章节数
 *
 * 状态全部由父组件传入（本组件只渲染、不持久化任何 state）。
 */
import { Check, Download, Globe, LogOut, Palette, Lock } from 'lucide-react';
import { toast } from 'sonner';
import { exportStory, type Chapter, type Story } from '../api';
import { metaLabel } from '../storyMeta';
import { SKIN_OPTIONS, type Skin } from '../useSkin';

type PillKind = 'length' | 'perspective' | 'audience' | 'genre' | 'era';

const PILL_STYLE: Record<PillKind, string> = {
  length: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200/60',
  perspective: 'bg-sky-50 text-sky-700 ring-1 ring-sky-200/60',
  audience: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200/60',
  genre: 'bg-amber-50 text-amber-700 ring-1 ring-amber-200/60',
  era: 'bg-rose-50 text-rose-700 ring-1 ring-rose-200/60',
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
    pills.push({ label: metaLabel('audience', story.audience), kind: 'audience' });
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
  skin,
  onSkinChange,
  skinMenuOpen,
  onToggleSkinMenu,
}: Props) {
  const metaPills = buildMetaPills(story);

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
    <header className="relative z-10 h-14 flex items-center justify-between gap-3 px-4 md:px-6 shrink-0">
      <div className="flex items-center gap-2 md:gap-3 min-w-0 flex-1">
        <button
          onClick={onGoHome}
          className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs text-stone-500 hover:bg-white hover:text-stone-900 transition shrink-0"
          title="退出到首页"
        >
          <LogOut size={13} />
          {!isMobile && '退出'}
        </button>

        <span className="text-sm font-bold text-stone-900 truncate shrink-0 max-w-[180px]">
          {story?.title ?? '懒人写作'}
        </span>

        {metaPills.length > 0 && (
          <div className="flex items-center gap-1.5 min-w-0 overflow-hidden">
            {metaPills.map((p, i) => (
              <span
                key={`${p.kind}-${i}`}
                className={`shrink-0 inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-medium whitespace-nowrap ${PILL_STYLE[p.kind]}`}
              >
                {p.label}
              </span>
            ))}
          </div>
        )}

        {story?.has_style_constraint && (
          <span
            className="shrink-0 inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-medium whitespace-nowrap bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200/60 cursor-default"
            title="该作品已设定文风约束，AI 生成时将自动遵循"
          >
            <Lock size={10} />
            文风已锁定
          </span>
        )}
      </div>

      <div className="flex items-center gap-2 md:gap-3 text-xs shrink-0">
        {view === 'write' && (
          <button
            onClick={onOpenWorld}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-white hover:text-stone-900 transition"
            title="打开世界观（人物、伏笔、关系、时间线）"
          >
            <Globe size={13} />
            {!isMobile && '世界观'}
          </button>
        )}
        {view === 'write' && (
          <div className="relative">
            <button
              onClick={() => onToggleSkinMenu(!skinMenuOpen)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-white hover:text-stone-900 transition"
              title="切换皮肤"
            >
              <Palette size={13} />
              {!isMobile && '皮肤'}
            </button>
            {skinMenuOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => onToggleSkinMenu(false)} />
                <div className="absolute right-0 top-full mt-1 z-40 w-36 rounded-xl bg-white border border-stone-200/80 shadow-lg overflow-hidden py-1">
                  {SKIN_OPTIONS.map((opt) => {
                    const active = skin === opt.value;
                    return (
                      <button
                        key={opt.value}
                        onClick={() => {
                          onSkinChange(opt.value as Skin);
                          onToggleSkinMenu(false);
                        }}
                        className={`w-full flex items-center justify-between gap-2 px-3 py-2 text-xs transition ${
                          active ? 'text-emerald-700 bg-emerald-50' : 'text-stone-700 hover:bg-stone-50'
                        }`}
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
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-emerald-500 hover:bg-emerald-600 transition disabled:opacity-40 disabled:cursor-not-allowed"
          title="把当前作品打包导出 zip"
        >
          <Download size={13} />
          {!isMobile && '导出'}
        </button>

        <span className="px-2.5 py-1 rounded-full bg-white/70 border border-stone-200/80 text-stone-700 font-medium tabular-nums">
          第 {currentChapter?.chapter_number ?? '–'} / {chaptersCount} 章
        </span>
      </div>
    </header>
  );
}
