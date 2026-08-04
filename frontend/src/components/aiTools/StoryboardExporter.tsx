/**
 * 分镜脚本导出：选择章节 → AI 生成结构化分镜脚本 → 表格展示 + 导出 JSON/Markdown。
 * 预留视频 API 扩展点（每个镜头的 image_prompt / video_prompt 可直接复制到视频工具）。
 */
import { useEffect, useState } from 'react';
import { Clapperboard, Copy, Download, FileJson, Film, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { generateStoryboardScript, listChapters, type Chapter, type StoryboardResult } from '../../lib/api';

const STYLES = ['竖屏短剧', '横屏短剧', '电影感'] as const;

interface Props {
  storyId: number;
}

export default function StoryboardExporter({ storyId }: Props) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [loadingChapters, setLoadingChapters] = useState(true);
  const [chapterId, setChapterId] = useState<number | null>(null);
  const [style, setStyle] = useState<string>(STYLES[0]);
  const [shotsPerScene, setShotsPerScene] = useState(6);
  const [result, setResult] = useState<StoryboardResult | null>(null);
  const [generating, setGenerating] = useState(false);
  const [expandedShot, setExpandedShot] = useState<number | null>(null);

  useEffect(() => {
    setLoadingChapters(true);
    listChapters(storyId)
      .then((chs) => {
        setChapters(chs);
        if (chs.length > 0) setChapterId(chs[0].id);
      })
      .catch(() => toast.error('加载章节失败'))
      .finally(() => setLoadingChapters(false));
  }, [storyId]);

  const generate = async () => {
    if (!chapterId) {
      toast.error('请选择章节');
      return;
    }
    setGenerating(true);
    setResult(null);
    try {
      const res = await generateStoryboardScript(chapterId, { style, shots_per_scene: shotsPerScene });
      setResult(res);
    } catch (e) {
      toast.error(`生成分镜失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setGenerating(false);
    }
  };

  const exportJson = () => {
    if (!result) return;
    const blob = new Blob([JSON.stringify(result.shots, null, 2)], { type: 'application/json' });
    downloadBlob(blob, '分镜脚本.json');
  };

  const exportMarkdown = () => {
    if (!result) return;
    const blob = new Blob([result.markdown], { type: 'text/markdown;charset=utf-8' });
    downloadBlob(blob, '分镜脚本.md');
  };

  const copyAll = async () => {
    if (!result) return;
    await navigator.clipboard.writeText(result.markdown);
    toast.success('分镜脚本已复制（Markdown 格式）');
  };

  const downloadBlob = (blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`已导出 ${filename}`);
  };

  const formatDuration = (sec: number) => {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return m > 0 ? `${m}分${s}秒` : `${s}秒`;
  };

  return (
    <div className="max-w-5xl mx-auto space-y-5">
      {/* 参数区 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4 flex flex-wrap items-center gap-4">
        <div className="flex items-center gap-2">
          <Film size={15} className="text-indigo-500" />
          <span className="text-xs font-medium text-stone-600">章节</span>
          <select
            value={chapterId ?? ''}
            onChange={(e) => setChapterId(Number(e.target.value) || null)}
            className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-indigo-200 max-w-[180px]"
          >
            {loadingChapters && <option>加载中…</option>}
            {chapters.map((ch) => (
              <option key={ch.id} value={ch.id}>
                第{ch.chapter_number}章 {ch.title || '未命名'}
              </option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-stone-600">风格</span>
          <select
            value={style}
            onChange={(e) => setStyle(e.target.value)}
            className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-indigo-200"
          >
            {STYLES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-stone-600">每场景镜头数</span>
          <select
            value={shotsPerScene}
            onChange={(e) => setShotsPerScene(Number(e.target.value))}
            className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-indigo-200"
          >
            {[4, 6, 8, 10, 12].map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </div>
        <button
          onClick={generate}
          disabled={generating || !chapterId}
          className="ml-auto inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-indigo-500 text-white hover:bg-indigo-600 disabled:opacity-40 disabled:cursor-not-allowed transition shadow-sm"
        >
          {generating ? <Loader2 size={14} className="animate-spin" /> : <Clapperboard size={14} />}
          {generating ? '正在生成…' : '生成分镜'}
        </button>
      </section>

      {/* 结果区 */}
      {result && (
        <>
          <section className="rounded-xl border border-stone-200/70 bg-white overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 border-b border-stone-100">
              <span className="text-xs font-medium text-stone-600">
                共 {result.shots.length} 个镜头 · 总时长约 {formatDuration(result.total_duration_sec)}
              </span>
              <div className="flex gap-1.5">
                <button onClick={copyAll} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-100 transition">
                  <Copy size={12} /> 复制全部
                </button>
                <button onClick={exportMarkdown} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-100 transition">
                  <Download size={12} /> 导出 Markdown
                </button>
                <button onClick={exportJson} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-stone-600 hover:bg-stone-100 transition">
                  <FileJson size={12} /> 导出 JSON
                </button>
              </div>
            </div>

            {/* 分镜表格 */}
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-stone-50/80 text-stone-500 text-left">
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">场景</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">镜头</th>
                    <th className="px-3 py-2.5 font-medium min-w-[160px]">画面描述</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">镜头运动</th>
                    <th className="px-3 py-2.5 font-medium min-w-[120px]">对白</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">情绪</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">时长</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">音效</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-100">
                  {result.shots.map((shot, idx) => (
                    <tr
                      key={idx}
                      className="hover:bg-indigo-50/40 cursor-pointer transition"
                      onClick={() => setExpandedShot(expandedShot === idx ? null : idx)}
                      title="点击查看 AI 绘图/视频 prompt"
                    >
                      <td className="px-3 py-2.5 whitespace-nowrap font-medium text-stone-700">S{shot.scene}</td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-stone-500">{shot.scene}-{shot.shot}</td>
                      <td className="px-3 py-2.5 text-stone-800">{shot.scene_description}</td>
                      <td className="px-3 py-2.5 text-stone-600 whitespace-nowrap">{shot.camera}</td>
                      <td className="px-3 py-2.5 text-stone-700">
                        {shot.dialogue ? (
                          <span><span className="text-indigo-500 font-medium">{shot.speaker}：</span>{shot.dialogue}</span>
                        ) : (
                          <span className="text-stone-300">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-stone-500">{shot.emotion}</td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-stone-500">{shot.duration_sec}s</td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-stone-500">{shot.sfx || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* 展开的 prompt 详情 */}
          {expandedShot !== null && result.shots[expandedShot] && (
            <section className="rounded-xl border border-indigo-200/70 bg-indigo-50/40 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-indigo-700">
                  镜头 {result.shots[expandedShot].scene}-{result.shots[expandedShot].shot} · AI Prompt
                </span>
                <button onClick={() => setExpandedShot(null)} className="text-xs text-stone-400 hover:text-stone-700">收起</button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="rounded-lg bg-white border border-indigo-100 p-3">
                  <div className="text-[11px] font-medium text-indigo-500 mb-1.5">Image Prompt（文生图）</div>
                  <p className="text-xs text-stone-700 leading-relaxed">{result.shots[expandedShot].image_prompt}</p>
                  <button
                    onClick={() => { navigator.clipboard.writeText(result.shots[expandedShot].image_prompt); toast.success('已复制 Image Prompt'); }}
                    className="mt-2 text-[11px] text-indigo-500 hover:text-indigo-700 transition"
                  >
                    复制
                  </button>
                </div>
                <div className="rounded-lg bg-white border border-indigo-100 p-3">
                  <div className="text-[11px] font-medium text-indigo-500 mb-1.5">Video Prompt（文生视频）</div>
                  <p className="text-xs text-stone-700 leading-relaxed">{result.shots[expandedShot].video_prompt}</p>
                  <button
                    onClick={() => { navigator.clipboard.writeText(result.shots[expandedShot].video_prompt); toast.success('已复制 Video Prompt'); }}
                    className="mt-2 text-[11px] text-indigo-500 hover:text-indigo-700 transition"
                  >
                    复制
                  </button>
                </div>
              </div>
              <p className="text-[11px] text-stone-400">
                提示：可将 Image Prompt 粘贴到 Midjourney / Stable Diffusion，Video Prompt 粘贴到可灵 / Runway 等视频生成工具。
              </p>
            </section>
          )}
        </>
      )}

      {/* 空状态 */}
      {!result && !generating && (
        <div className="rounded-xl border border-dashed border-stone-200 py-12 text-center">
          <Film size={28} className="mx-auto text-stone-300" />
          <p className="mt-3 text-xs text-stone-400">选择章节后点击「生成分镜」，AI 将输出结构化分镜脚本</p>
          <p className="mt-1 text-[11px] text-stone-300">每个镜头含画面描述、对白、镜头运动、时长，以及可直接使用的 AI 绘图/视频 prompt</p>
        </div>
      )}
    </div>
  );
}
