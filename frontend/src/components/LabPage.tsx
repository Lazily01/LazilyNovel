/**
 * 实验室 v2「暗房」：还没出关的实验功能，正在这里显影。
 * 概念：红灯（safelight）+ 显影盘（PLATE）+ 「实验性」朱章；
 * 整间屋子压暗，是主馆之外的小房间。点击行为保持不变（toast 提示）。
 * 样式层：lab-v2.css（token 依赖 home-v2.css）。
 */
import { toast } from 'sonner';
import { ArrowRight, BookImage, Clapperboard, FlaskConical, Headphones, type LucideIcon } from 'lucide-react';
import Sidebar, { type SidebarKey } from './Sidebar';
import './lab-v2.css';

interface Props {
  onOpenApiKey: () => void;
  onNavigate: (key: SidebarKey) => void;
}

interface LabItem {
  key: string;
  name: string;
  desc: string;
  icon: LucideIcon;
}

const LAB_ITEMS: LabItem[] = [
  {
    key: 'manga',
    name: '漫画工坊',
    desc: '把小说章节生成漫画分镜图，保持角色外貌一致性',
    icon: BookImage,
  },
  {
    key: 'audio',
    name: '有声书 / TTS',
    desc: '把正文转成朗读音频，试听或整本生成',
    icon: Headphones,
  },
  {
    key: 'script',
    name: '短剧改编',
    desc: '把小说改编成短剧剧本与分镜脚本',
    icon: Clapperboard,
  },
];

export default function LabPage({ onOpenApiKey, onNavigate }: Props) {
  return (
    <div className="h-screen flex flex-col md:flex-row bg-[var(--c-bg)] text-stone-800 gap-3 p-3">
      <Sidebar active="lab" onChange={onNavigate} onOpenApiKey={onOpenApiKey} />

      <main className="hv2-shell flex-1 flex flex-col min-w-0 rounded-2xl border border-[var(--c-border)] shadow-sm overflow-hidden">
        <div className="hv2-noise" />
        <div className="hv2-orb hv2-orb-a" />
        <div className="hv2-orb hv2-orb-b" />

        <div className="lb2-inner">
          <div className="lb2-scroll">
            <div className="lb2-room">
              {/* 门牌 */}
              <header className="lb2-mast">
                <div>
                  <div className="lb2-kicker">暗房 · DARKROOM</div>
                  <h1 className="lb2-title">实验室</h1>
                  <p className="lb2-sub">
                    红灯亮着。还没出关的实验功能在这里显影——后端能力已就绪，界面正在逐步冲洗出来。
                  </p>
                </div>
                <div className="lb2-status">
                  <i /> {LAB_ITEMS.length} 项显影中
                </div>
              </header>
              <div className="lb2-rule" />

              {/* 显影盘 */}
              <div className="lb2-trays">
                {LAB_ITEMS.map(({ key, name, desc, icon: Icon }, i) => (
                  <button
                    key={key}
                    className="lb2-tray"
                    style={{ animationDelay: `${i * 0.08}s` }}
                    onClick={() => toast.info(`${name}：实验功能，界面待恢复`)}
                  >
                    <div className="lb2-plate">PLATE {String(i + 1).padStart(2, '0')}</div>
                    <div className="lb2-tray-head">
                      <span className="lb2-icon">
                        <Icon size={17} />
                      </span>
                      <span className="lb2-name">{name}</span>
                      <span className="lb2-seal">实验性</span>
                    </div>
                    <p className="lb2-desc">{desc}</p>
                    <div className="lb2-state">
                      <span className="dev">显影中 · 界面待恢复</span>
                      <span className="go">
                        敲门看看 <ArrowRight size={11} />
                      </span>
                    </div>
                  </button>
                ))}
              </div>

              {/* 空盘 */}
              <div className="lb2-empty">
                <FlaskConical size={20} className="mx-auto" />
                <p className="mt-2">
                  空着的显影盘，留给下一个实验
                  <br />
                  后端能力已就绪，前端界面逐步恢复
                </p>
              </div>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
