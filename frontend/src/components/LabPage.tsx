/**
 * 实验室「实验台」：新想法在这里试，活下来的毕业进主馆，死掉的撤下。
 *
 * 分组：
 * - 创作实验（可用）：漫画工坊 / 有声书 / 短剧改编 —— 故事记忆的内容出口
 * - 世界观实验（实验）：大纲规划 / 文风指纹 / 场景库 —— 分析引擎的试验场
 * 世界观实验在世界观壳（/world/:id）内打开，不复制页面。
 * 样式层：lab-v2.css（token 对齐 index.css 的暖石纸张体系）。
 */
import { useEffect, useState } from 'react';
import {
  ArrowRight, BookImage, Clapperboard, FlaskConical, Headphones,
  LayoutGrid, MapPin, ScanText, type LucideIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { listStories, type Story } from '../lib/api/stories';
import Sidebar, { type SidebarKey } from './Sidebar';
import MangaWorkshop from './lab/MangaWorkshop';
import AudiobookStudio from './lab/AudiobookStudio';
import ScriptStudio from './lab/ScriptStudio';
import './lab-v2.css';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  /** 世界观实验入口：跳到 /world/:id?tab=xxx */
  onOpenWorldExp: (storyId: number, tab: WorldExpTab) => void;
  /** 短剧骨架落盘后进入写作页 */
  onOpenScriptStory: (storyId: number) => void;
}

export type WorldExpTab = 'chapmap' | 'style' | 'scenes';

interface LabItem {
  key: string;
  name: string;
  desc: string;
  meta: string;
  icon: LucideIcon;
  ready: boolean;
  onClick: () => void;
}

export default function LabPage({ onOpenApiKey, onNavigate, onOpenWorldExp, onOpenScriptStory }: Props) {
  const [view, setView] = useState<'home' | 'manga' | 'audio' | 'script'>('home');
  const [stories, setStories] = useState<Story[]>([]);
  const [pendingWorldTab, setPendingWorldTab] = useState<WorldExpTab | null>(null);

  useEffect(() => {
    listStories().then(setStories).catch(() => {});
  }, []);

  const openWorldExp = (tab: WorldExpTab) => {
    if (stories.length === 0) {
      toast.error('还没有作品，先去书架导入一部小说');
      return;
    }
    if (stories.length === 1) {
      onOpenWorldExp(stories[0].id, tab);
      return;
    }
    setPendingWorldTab(tab);
  };

  const items: LabItem[] = [
    {
      key: 'manga',
      name: '漫画工坊',
      desc: '把章节变成漫画分镜。角色外貌由故事记忆里的角色卡与参考图保持一致。',
      meta: '分镜提取 → 流式出图 → 单张重绘',
      icon: BookImage,
      ready: true,
      onClick: () => setView('manga'),
    },
    {
      key: 'audio',
      name: '有声书',
      desc: '正文转朗读音频。每个角色分派一个音色，旁白一个音色，各说各话。',
      meta: '角色音色映射 · 逐段合成拼接',
      icon: Headphones,
      ready: true,
      onClick: () => setView('audio'),
    },
    {
      key: 'script',
      name: '短剧改编',
      desc: '把小说改编成短剧剧本。伏笔与时间线直接进剧本，人物不走样。',
      meta: '骨架五件套 → 逐集剧本题',
      icon: Clapperboard,
      ready: true,
      onClick: () => setView('script'),
    },
    {
      key: 'chapmap',
      name: '大纲规划',
      desc: '全书大纲：规划结构对照写作进度，哪卷缺戏一眼看清。',
      meta: '卷级目标 · 章节节拍 · 伏笔埋收',
      icon: LayoutGrid,
      ready: false,
      onClick: () => openWorldExp('chapmap'),
    },
    {
      key: 'style',
      name: '文风指纹',
      desc: '采样前中后章节，提取七维文风画像，续写不跑味。',
      meta: '语调 · 节奏 · 句式 · 避讳',
      icon: ScanText,
      ready: false,
      onClick: () => openWorldExp('style'),
    },
    {
      key: 'scenes',
      name: '场景库',
      desc: '故事里出现过的地点场景，集中陈列，找「某地戏份」不再翻原文。',
      meta: '地点 · 场景词条',
      icon: MapPin,
      ready: false,
      onClick: () => openWorldExp('scenes'),
    },
  ];

  const creationItems = items.slice(0, 3);
  const worldItems = items.slice(3);

  // ── 内页视图 ──
  if (view === 'manga') {
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
        <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
        <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
          <MangaWorkshop onBack={() => setView('home')} />
        </main>
      </div>
    );
  }
  if (view === 'audio') {
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
        <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
        <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
          <AudiobookStudio onBack={() => setView('home')} />
        </main>
      </div>
    );
  }
  if (view === 'script') {
    return (
      <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
        <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />
        <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
          <ScriptStudio onBack={() => setView('home')} onOpenScript={onOpenScriptStory} />
        </main>
      </div>
    );
  }

  // ── 实验台首页 ──
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
        <div className="hv2-noise" />

        <div className="lb2-inner">
          <div className="lb2-scroll">
            <div className="lb2-room">
              {/* 刊头 */}
              <header className="lb2-mast">
                <div>
                  <div className="lb2-kicker">Lab · 实验台</div>
                  <h1 className="lb2-title">实验室</h1>
                  <p className="lb2-sub">
                    新想法在这里试，<b>活下来的毕业进主馆，死掉的撤下</b>。所有实验都吃同一份故事记忆——角色、伏笔、时间线，不是孤岛工具。
                  </p>
                </div>
                <div className="lb2-status">
                  <i />
                  {creationItems.filter((x) => x.ready).length} 个可用 · {worldItems.length} 个实验中
                </div>
              </header>
              <div className="lb2-rule" />

              {/* 创作实验 */}
              <section className="lb2-group">
                <div className="lb2-group-head">
                  <h2 className="lb2-group-name">创作实验</h2>
                  <span className="lb2-group-note">故事记忆的内容出口</span>
                </div>
                <div className="lb2-trays">
                  {creationItems.map(({ key, name, desc, meta, icon: Icon, ready, onClick }) => (
                    <button key={key} className="lb2-tray" onClick={onClick}>
                      <div className="lb2-tray-head">
                        <span className="lb2-icon">
                          <Icon size={17} />
                        </span>
                        <span className="lb2-name">{name}</span>
                        <span className={`lb2-seal ${ready ? 'lb2-seal-ready' : ''}`}>{ready ? '可用' : '实验'}</span>
                      </div>
                      <p className="lb2-desc">{desc}</p>
                      <div className="lb2-state">
                        <span className="lb2-meta">{meta}</span>
                        <span className="go">
                          进入 <ArrowRight size={11} />
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
              </section>

              {/* 世界观实验 */}
              <section className="lb2-group">
                <div className="lb2-group-head">
                  <h2 className="lb2-group-name">世界观实验</h2>
                  <span className="lb2-group-note">分析引擎的试验场 · 在世界观里打开</span>
                </div>
                <div className="lb2-trays">
                  {worldItems.map(({ key, name, desc, meta, icon: Icon, onClick }) => (
                    <button key={key} className="lb2-tray" onClick={onClick}>
                      <div className="lb2-tray-head">
                        <span className="lb2-icon">
                          <Icon size={17} />
                        </span>
                        <span className="lb2-name">{name}</span>
                        <span className="lb2-seal">实验</span>
                      </div>
                      <p className="lb2-desc">{desc}</p>
                      <div className="lb2-state">
                        <span className="lb2-meta">{meta}</span>
                        <span className="go">
                          进入 <ArrowRight size={11} />
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
              </section>

              {/* 实验守则 */}
              <div className="lb2-code">
                <b>实验守则</b>
                <span>验证成功的实验「毕业」进主馆（作品 / 写作 / 设定），失败的撤下。出图与生成会消耗你的模型额度。</span>
              </div>
            </div>
          </div>
        </div>
      </main>

      {/* 世界观实验：多作品时选择哪一本 */}
      {pendingWorldTab && (
        <div className="lb2-modal" onClick={() => setPendingWorldTab(null)}>
          <div className="lb2-modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="lb2-modal-head">
              <FlaskConical size={16} />
              <span>选一部作品，打开世界观实验</span>
            </div>
            <div className="lb2-modal-list">
              {stories.map((s) => (
                <button
                  key={s.id}
                  className="lb2-modal-item"
                  onClick={() => {
                    const tab = pendingWorldTab;
                    setPendingWorldTab(null);
                    onOpenWorldExp(s.id, tab);
                  }}
                >
                  <span className="lb2-modal-title">{s.title}</span>
                  <span className="lb2-modal-meta">
                    {s.chapter_count ?? 0} 章
                    <ArrowRight size={12} />
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
