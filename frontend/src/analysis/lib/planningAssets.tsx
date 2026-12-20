/**
 * 规划资产共享 hook：世界观各 Tab 展示「一句话建书」生成的规划资产。
 *
 * 数据源（主应用 API）：
 * - 故事圣经：/api/stories/{id}/analysis-results（analysis_type=story_bible）
 * - 创作材料：/api/stories/{id}/craft/{kind}（dna/beats/confirmation/progress）
 */
import { useEffect, useState, type ReactNode } from 'react';
import { fetchCraftDoc } from '../../lib/api/craft';
import { getStory } from '../../lib/api/stories';
import { request } from '../../lib/api/client';
import { getAnalysisResult, listAnalysisResults } from '../../lib/api/writingContext';

export interface BibleData {
  platform?: string;
  word_count?: number;
  golden_finger?: string;
  protagonist?: Record<string, string>;
  core_conflict?: string;
  mainline?: Record<string, string>;
  world_rules?: string[];
  supporting_cast?: { name?: string; role?: string; function?: string; contempt?: string }[];
  emotion_agents?: { name?: string; feedback?: string; habit?: string }[];
  foreshadowing_plan?: {
    seed?: string;
    setup_chapter?: number;
    payoff?: string;
    payoff_chapter?: number;
  }[];
}

export interface StoryMeta {
  description?: string;
  tone?: string;
  genre?: string;
  audience?: string;
}

export interface PlanningAssets {
  bible: BibleData | null;
  docs: Record<string, string>;
  meta: StoryMeta | null;
  loading: boolean;
}

export function usePlanningAssets(novelId: string | undefined): PlanningAssets {
  const [bible, setBible] = useState<BibleData | null>(null);
  const [docs, setDocs] = useState<Record<string, string>>({});
  const [meta, setMeta] = useState<StoryMeta | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const storyId = Number(novelId);
    if (!novelId || !storyId) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const { results } = await listAnalysisResults(storyId, 30);
        const bibleRow = results.find((r) => String(r.analysis_type) === 'story_bible');
        let bibleData: BibleData | null = null;
        if (bibleRow) {
          const detail = await getAnalysisResult(storyId, bibleRow.id);
          bibleData = (detail.payload ?? null) as BibleData | null;
        }
        const docMap: Record<string, string> = {};
        for (const kind of ['dna', 'beats', 'confirmation', 'progress'] as const) {
          try {
            const doc = await fetchCraftDoc(storyId, kind);
            if (doc?.content) docMap[kind] = doc.content;
          } catch {
            // 该材料不存在：跳过
          }
        }
        // 作品元信息：开篇概要 / 文风 / 题材 / 读者
        let storyMeta: StoryMeta = {};
        try {
          const s = await getStory(storyId);
          storyMeta = {
            description: s.description,
            genre: s.genre,
            audience: s.audience,
          };
        } catch {
          // 忽略
        }
        try {
          const sc = await request(`/api/stories/${storyId}/style-constraint`);
          const c = (sc as { constraint?: { tone?: string } | null }).constraint;
          if (c?.tone) storyMeta.tone = c.tone;
        } catch {
          // 忽略
        }
        if (cancelled) return;
        setBible(bibleData);
        setDocs(docMap);
        setMeta(storyMeta);
      } catch {
        // 规划资产加载失败：各页静默降级（不显示规划层）
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [novelId]);

  return { bible, docs, meta, loading };
}

/** 规划区块通用外壳：标题 + 内容（warm-editorial 风格） */
export function PlanningSection({
  title,
  source,
  badge,
  children,
}: {
  title: string;
  /** 来源标注（如 一句话建书时设定） */
  source?: string;
  /** 头部右侧角标（如 每章字数） */
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="wb-card">
      <div className="wb-head">
        <span className="wb-pill">规划</span>
        <h2 className="wb-title">{title}</h2>
        {source && <span className="wb-source">{source}</span>}
        {badge && <span className="wb-badge">{badge}</span>}
      </div>
      {children}
    </section>
  );
}
