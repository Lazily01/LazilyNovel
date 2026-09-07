/**
 * 创作规划文档页：情绪节拍表 / 故事规划确认表 / 进度账本 全文
 * 2026-09-07：从总览页基座拆出独立成页（总览只保留故事圣经摘要）。
 */
import { FileCheck2, HeartPulse, TrendingUp } from 'lucide-react';
import { useParams } from 'react-router-dom';
import { usePlanningAssets } from '../lib/planningAssets';
import { renderMd } from '../../lib/mdRender';

interface DocItem {
  key: 'confirmation' | 'beats' | 'progress';
  icon: React.ReactNode;
  title: string;
  sub: string;
  body?: string;
}

export default function DocsPage() {
  const { novelId } = useParams<{ novelId: string }>();
  const { docs, loading } = usePlanningAssets(novelId);

  const items: DocItem[] = [
    {
      key: 'confirmation',
      icon: <FileCheck2 size={13} />,
      title: '故事规划确认表',
      sub: '书名 / 平台 / 冲突 / 主角 / 字数',
      body: docs.confirmation,
    },
    {
      key: 'beats',
      icon: <HeartPulse size={13} />,
      title: '情绪节拍表',
      sub: '完整节拍 · 写作时对照',
      body: docs.beats,
    },
    {
      key: 'progress',
      icon: <TrendingUp size={13} />,
      title: '创作进度账本',
      sub: '每5章更新一次',
      body: docs.progress,
    },
  ];

  return (
    <div className="px-6 py-5">
      <header className="mb-4 flex items-end justify-between">
        <div>
          <div className="text-[10px] font-bold tracking-[0.24em]" style={{ color: 'var(--c-brand-brown)' }}>
            创作规划
          </div>
          <h2 className="font-display text-lg font-black" style={{ color: 'var(--c-text)' }}>
            节拍 · 确认 · 账本
          </h2>
        </div>
      </header>

      {loading ? (
        <p className="text-xs text-[var(--c-text-mute)]">正在读取规划文档…</p>
      ) : (
        <div className="space-y-4">
          {items.map((it) =>
            it.body ? (
              <section key={it.key} className="wb-card">
                <div className="wb-head">
                  <span className="wb-pill">文档</span>
                  <h3 className="wb-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 7, margin: 0 }}>
                    {it.icon} {it.title}
                  </h3>
                  <span className="wb-source">{it.sub}</span>
                </div>
                <div
                  className="pm-md"
                  style={{ padding: '14px 24px 18px' }}
                  dangerouslySetInnerHTML={{ __html: renderMd(it.body) }}
                />
              </section>
            ) : null,
          )}
          {items.every((it) => !it.body) && (
            <div className="rounded-xl border border-dashed border-[var(--c-border-strong)] p-6 text-center text-xs text-[var(--c-text-mute)]">
              暂无规划文档——用「一句话创作」建书后，这里会沉淀确认表与节拍表。
            </div>
          )}
        </div>
      )}
    </div>
  );
}
