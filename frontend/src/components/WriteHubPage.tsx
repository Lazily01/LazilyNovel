/**
 * 写作页 v2「原稿房」：进行中的稿子都收在这里。
 * 概念：新建入口 = 三种稿纸（长篇卷宗 / 短篇单页 / 剧本脚本册）；
 * 作品库 = 桌上一叠插着书签的案卷（见 homePage/Bookshelf）。
 * 样式层：write-hub-v2.css（独立持有写作页基础样式）。
 */
import { useMemo } from 'react';
import { ArrowRight, Loader2, Plus, RotateCcw, Trash2, Upload } from 'lucide-react';
import { type SidebarKey } from './Sidebar';
import { Bookshelf } from './homePage/Bookshelf';
import { useStoryShelf } from '../hooks/useStoryShelf';
import { type Story } from '../lib/api';
import type { InterviewBrief } from '../lib/plan/interviewBrief';
import './write-hub-v2.css';

interface Props {
  onSelectStory: (story: Story) => void;
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  onOpenWorld?: (storyId: number, tab?: string) => void;
  /** 打开 AI 一句话建书向导（短剧入口复用，预选短剧） */
  onOpenGenWrite: (p: {
    prompt: string;
    genre: string;
    audience: string;
    length: string;
    resumeDraft?: boolean;
  }) => void;
  /** 访谈收集完 → 打开一句话写书的规划弹窗（不先建书） */
  onPlanFromInterview?: (brief: InterviewBrief) => void;
}

const SHEETS: Array<{
  mode: 'long' | 'short' | 'script';
  glyph: string;
  title: string;
  desc: string;
  go: string;
}> = [
  {
    mode: 'long',
    glyph: '長',
    title: '长篇写作',
    desc: '带卷章结构与作品记忆，适合连载长篇',
    go: '新建长篇',
  },
  {
    mode: 'short',
    glyph: '短',
    title: '短篇写作',
    desc: '轻量写作，一次成稿，适合短篇与随笔',
    go: '新建短篇',
  },
  {
    mode: 'script',
    glyph: '劇',
    title: '短剧写作',
    desc: '从点子到成剧：骨架五件套 + 逐集写短剧，爽点节奏有质量门把关',
    go: '新建短剧',
  },
];

function formatWords(n: number): string {
  if (!n) return '0 字';
  if (n >= 10000) return `${(n / 10000).toFixed(1)} 万字`;
  return `${n.toLocaleString()} 字`;
}

export default function WriteHubPage({ onSelectStory, onOpenWorld, onOpenGenWrite, onPlanFromInterview }: Props) {
  const shelf = useStoryShelf(onSelectStory, onPlanFromInterview);

  const totalWords = useMemo(
    () => shelf.stories.reduce((sum, s) => sum + (s.total_words ?? 0), 0),
    [shelf.stories],
  );

  return (
    <div className="flex-1 min-w-0 flex flex-col">

      <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
        <div className="hv2-noise" />
        <div className="hv2-orb hv2-orb-a" />
        <div className="hv2-orb hv2-orb-b" />

        <div className="wr2-inner">
          {/* 刊头 */}
          <header className="wr2-mast">
            <div>
              <div className="wr2-mast-kicker">原稿房 · MANUSCRIPTS</div>
              <h1 className="wr2-mast-title">原稿房</h1>
              <p className="wr2-mast-sub">每一部没写完的作品，稿子都收在这里。随时抽出来，接着写。</p>
            </div>
            <div className="wr2-mast-r">
              <div className="wr2-tally">
                <div className="v">{shelf.stories.length}</div>
                <div className="k">作品数</div>
              </div>
              <div className="wr2-tally">
                <div className="v">{formatWords(totalWords)}</div>
                <div className="k">总字数</div>
              </div>
              <button onClick={shelf.openImport} className="hv2-ghost text-xs">
                <Upload size={13} /> 导入长篇
              </button>
              <button onClick={shelf.openRestore} className="hv2-ghost text-xs">
                <RotateCcw size={13} /> 恢复备份
              </button>
              <button onClick={shelf.openTrash} className="hv2-ghost text-xs">
                <Trash2 size={13} /> 回收站
              </button>
            </div>
          </header>
          <div className="wr2-rule" />

          <div className="wr2-scroll">
            {/* 第一节 · 三种稿纸 */}
            <div className="wr2-cap">
              <span className="no">壹</span>
              <span className="t">开新稿</span>
              <span className="ln" />
            </div>
            <div className="wr2-sheets">
              {SHEETS.map(({ mode, glyph, title, desc, go }) => (
                <button
                  key={mode}
                  className="wr2-sheet"
                  onClick={() =>
                    mode === 'script'
                      // 读者默认「全频」：与首页一句话入口（CreateBar）保持一致，
                      // 避免向导「读者必填」校验一进来就卡住
                      ? onOpenGenWrite({ prompt: '', genre: '都市', audience: '全频', length: '短剧' })
                      : shelf.openNew(mode)
                  }
                >
                  <span className="wr2-sheet-glyph">{glyph}</span>
                  <div className="wr2-sheet-lines" />
                  <h3 className="wr2-sheet-t">{title}</h3>
                  <p className="wr2-sheet-d">{desc}</p>
                  <span className="wr2-sheet-go">
                    {go} <ArrowRight size={12} />
                  </span>
                </button>
              ))}
            </div>

            {/* 第二节 · 桌上案卷 */}
            <div className="wr2-cap">
              <span className="no">贰</span>
              <span className="t">作品列表</span>
              <span className="meta">{shelf.stories.length} 部作品</span>
              <span className="ln" />
              <button onClick={() => shelf.openNew()} className="hv2-ghost text-xs">
                <Plus size={13} /> 新建作品
              </button>
            </div>

            {shelf.loading ? (
              <div className="wr2-loading">
                <Loader2 size={14} className="animate-spin" />
                正在整理桌上的稿子…
              </div>
            ) : (
              <Bookshelf
                stories={shelf.stories}
                onSelect={onSelectStory}
                onCreate={shelf.openNew}
                onEdit={shelf.onEdit}
                onDelete={shelf.onDelete}
                onExport={shelf.onExport}
                onExportMd={shelf.onExportMd}
                onExportTxt={shelf.onExportTxt}
                onCover={shelf.onCover}
                onWorld={onOpenWorld ? (s) => onOpenWorld(s.id) : undefined}
                exportingId={shelf.exportingId}
              />
            )}
          </div>
        </div>

        {shelf.dialogs}
      </main>
    </div>
  );
}
