/**
 * 实验室「实验台」：新想法在这里试，活下来的毕业进主馆，死掉的撤下。
 *
 * 世界观实验：作品大纲 / 文风指纹 / 场景库 —— 分析引擎的试验场，
 * 在世界观壳（/world/:id）内打开，不复制页面。
 * 样式层：lab-v2.css（token 对齐 index.css 的暖石纸张体系）。
 *
 * 2026-09-22 砍掉「创作实验」三件套（漫画工坊 / 有声书 / 短剧改编）：
 * 全库 0 使用记录，且都不是这个产品要做的方向（作者的机器上从没跑过一次）。
 * 短剧作为**作品形态**仍然保留（向导里能建短剧、写作引擎有剧本模式）；
 * 砍掉的只是「把已有小说转成漫画/音频/剧本」这条实验线。
 */
import { useEffect, useState } from 'react';
import {
  ArrowRight,
  LayoutGrid, MapPin, ScanText, type LucideIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { listStories, type Story } from '../lib/api/stories';
import { type SidebarKey } from './Sidebar';
import AppModal from './shared/AppModal';
import './lab-v2.css';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
  /** 世界观实验入口：跳到 /world/:id?tab=xxx */
  onOpenWorldExp: (storyId: number, tab: WorldExpTab) => void;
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

export default function LabPage({ onOpenWorldExp }: Props) {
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
      key: 'chapmap',
      name: '作品大纲',
      desc: '作品大纲：规划结构对照写作进度，哪卷缺戏一眼看清。',
      meta: '卷级目标 · 章节节拍 · 伏笔埋收',
      icon: LayoutGrid,
      ready: true,
      onClick: () => openWorldExp('chapmap'),
    },
    {
      key: 'style',
      name: '文风指纹',
      desc: '采样前中后章节，提取七维文风画像，续写不跑味。',
      meta: '语调 · 节奏 · 句式 · 避讳',
      icon: ScanText,
      ready: true,
      onClick: () => openWorldExp('style'),
    },
    {
      key: 'scenes',
      name: '场景库',
      desc: '故事里出现过的地点场景，集中陈列，找「某地戏份」不再翻原文。',
      meta: '地点 · 场景词条',
      icon: MapPin,
      ready: true,
      onClick: () => openWorldExp('scenes'),
    },
  ];

  const worldItems = items;

  // ── 实验台首页 ──
  return (
    <div className="flex-1 min-w-0 flex flex-col">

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
                    新想法在这里试，<b>活下来的转正，死掉的撤下</b>。这里的实验都吃同一份故事记忆——角色、伏笔、时间线，不是孤岛工具。
                  </p>
                </div>
                <div className="lb2-status">
                  <i />
                  已转正 {worldItems.length} 项能力
                </div>
              </header>
              <div className="lb2-rule" />

              {/* 世界观实验 */}
              <section className="lb2-group">
                <div className="lb2-group-head">
                  <h2 className="lb2-group-name">世界观能力转正</h2>
                  <span className="lb2-group-note">已并入世界观「创作」栏目 · 也可从这里按书直达</span>
                </div>
                <div className="lb2-trays">
                  {worldItems.map(({ key, name, desc, meta, icon: Icon, ready, onClick }) => (
                    <button key={key} className="lb2-tray" onClick={onClick}>
                      <div className="lb2-tray-head">
                        <span className="lb2-icon">
                          <Icon size={17} />
                        </span>
                        <span className="lb2-name">{name}</span>
                        <span className={ready ? 'lb2-seal lb2-seal-ready' : 'lb2-seal'}>
                          {ready ? '已并入世界观' : '实验'}
                        </span>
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
                <span>验证成功的实验「毕业」进入正式功能（作品 / 写作 / 世界观），失败的撤下。实验里的生成同样消耗你的模型额度。</span>
              </div>
            </div>
          </div>
        </div>
      </main>

      {/* 世界观实验：多作品时选择哪一本 */}
      {pendingWorldTab && (
        <AppModal
          title="选一部作品"
          description="选择一个世界观工作台打开此视角。"
          onClose={() => setPendingWorldTab(null)}
          size="sm"
        >
          <div className="lb2-modal-list px-6 py-4">
            {stories.map((s) => (
              <button
                key={s.id}
                type="button"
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
        </AppModal>
      )}
    </div>
  );
}
