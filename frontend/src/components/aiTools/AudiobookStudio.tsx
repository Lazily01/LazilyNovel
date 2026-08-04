/**
 * 有声书工作室：选择章节 → 分配角色音色 → 生成多角色配音音频 → 在线试听/下载。
 * 多引擎适配：Edge TTS（免费）/ MiniMax（付费）。
 */
import { useEffect, useRef, useState } from 'react';
import { Download, Headphones, Loader2, Play, Plus, Square, Volume2, X } from 'lucide-react';
import { toast } from 'sonner';
import {
  getAudiobookStatus,
  getVoices,
  previewTTS,
  startAudiobook,
  type TTSVoice,
} from '../../lib/api/audio';
import { getStoryCharacters, listChapters, type Chapter } from '../../lib/api';

interface Props {
  storyId: number;
}

/** 从角色设定文本中提取角色名（启发式）。*/
function extractCharacterNames(text: string): string[] {
  if (!text.trim()) return [];
  const names = new Set<string>();
  for (const line of text.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    // 匹配 "名字：xxx" / "名字: xxx" / "**名字**：xxx" / "【名字】xxx" / "- 名字：xxx"
    const m = trimmed.match(/^(?:[-•*]\s*)?(?:\*\*)?([^：:，,。\s]{1,10})(?:\*\*)?(?:\s*[：:【])/);
    if (m && m[1].length >= 1 && m[1].length <= 10) {
      names.add(m[1]);
    }
  }
  return [...names].slice(0, 12);
}

export default function AudiobookStudio({ storyId }: Props) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [loadingChapters, setLoadingChapters] = useState(true);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [engine, setEngine] = useState<'edge' | 'minimax'>('edge');
  const [voices, setVoices] = useState<TTSVoice[]>([]);
  const [characterNames, setCharacterNames] = useState<string[]>([]);
  const [voiceMap, setVoiceMap] = useState<Record<string, string>>({});
  const [narratorVoice, setNarratorVoice] = useState('zh-CN-YunyangNeural');
  const [newCharName, setNewCharName] = useState('');

  // 生成状态
  const [taskId, setTaskId] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState('');
  const [taskMessage, setTaskMessage] = useState('');
  const [audioUrl, setAudioUrl] = useState<string | null>(null);

  // 试听
  const [previewing, setPreviewing] = useState(false);
  const audioRef = useRef<HTMLAudioElement>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 加载章节
  useEffect(() => {
    setLoadingChapters(true);
    listChapters(storyId)
      .then((chs) => setChapters(chs))
      .catch(() => toast.error('加载章节失败'))
      .finally(() => setLoadingChapters(false));
  }, [storyId]);

  // 加载角色名
  useEffect(() => {
    getStoryCharacters(storyId)
      .then(({ characters }) => {
        setCharacterNames(extractCharacterNames(characters || ''));
      })
      .catch(() => { /* 无角色设定也正常 */ });
  }, [storyId]);

  // 加载音色列表
  useEffect(() => {
    getVoices(engine)
      .then(({ voices: vs }) => setVoices(vs))
      .catch(() => toast.error('加载音色列表失败'));
  }, [engine]);

  // 音色列表或角色变化时：清理无效映射 + 填充未分配的音色
  useEffect(() => {
    if (voices.length === 0) return;
    const validIds = new Set(voices.map((v) => v.id));
    setVoiceMap((prev) => {
      let changed = false;
      const map: Record<string, string> = {};
      for (const [name, vid] of Object.entries(prev)) {
        if (characterNames.includes(name)) {
          if (validIds.has(vid)) {
            map[name] = vid;
          } else {
            map[name] = voices[0].id;
            changed = true;
          }
        } else {
          changed = true; // 已删除的角色
        }
      }
      characterNames.forEach((name, i) => {
        if (!map[name]) {
          map[name] = voices[i % voices.length].id;
          changed = true;
        }
      });
      return changed ? map : prev;
    });
    setNarratorVoice((prev) => (validIds.has(prev) ? prev : voices[0].id));
  }, [voices, characterNames]);

  // 轮询任务状态
  useEffect(() => {
    if (!taskId) return;
    pollRef.current = setInterval(async () => {
      try {
        const res = await getAudiobookStatus(storyId, taskId);
        setTaskStatus(res.status);
        setTaskMessage(res.message);
        if (res.status === 'completed' && res.audio_url) {
          setAudioUrl(res.audio_url);
          stopPolling();
        } else if (res.status === 'failed') {
          toast.error(`有声书生成失败：${res.message}`);
          stopPolling();
        }
      } catch {
        stopPolling();
      }
    }, 3000);
    return () => stopPolling();
  }, [taskId, storyId]);

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  const toggle = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const addCharacter = () => {
    const name = newCharName.trim();
    if (!name) return;
    if (characterNames.includes(name)) {
      toast.error('角色已存在');
      return;
    }
    setCharacterNames((prev) => [...prev, name]);
    setVoiceMap((prev) => ({ ...prev, [name]: voices.length > 0 ? voices[0].id : '' }));
    setNewCharName('');
  };

  const removeCharacter = (name: string) => {
    setCharacterNames((prev) => prev.filter((n) => n !== name));
    setVoiceMap((prev) => {
      const map = { ...prev };
      delete map[name];
      return map;
    });
  };

  const handlePreview = async () => {
    if (!narratorVoice) {
      toast.error('请选择旁白音色');
      return;
    }
    setPreviewing(true);
    try {
      const url = await previewTTS('夜幕降临，城市的灯火次第亮起。她站在窗前，轻轻叹了口气。', narratorVoice, engine);
      if (audioRef.current) {
        audioRef.current.src = url;
        audioRef.current.play();
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '试听失败');
    } finally {
      setPreviewing(false);
    }
  };

  const handleGenerate = async () => {
    if (selected.size === 0) {
      toast.error('请至少选择一个章节');
      return;
    }
    setTaskId(null);
    setAudioUrl(null);
    setTaskStatus('processing');
    setTaskMessage('正在启动任务…');
    try {
      const ids = chapters.filter((c) => selected.has(c.id)).map((c) => c.id);
      const res = await startAudiobook(storyId, {
        chapter_ids: ids,
        engine,
        voice_map: voiceMap,
        narrator_voice: narratorVoice,
      });
      setTaskId(res.task_id);
      setTaskMessage(res.message);
    } catch (e) {
      setTaskStatus('failed');
      toast.error(`启动失败：${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const processing = taskId !== null && taskStatus === 'processing';

  return (
    <div className="max-w-4xl mx-auto space-y-5">
      {/* 章节选择 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-stone-800 flex items-center gap-1.5">
            <Headphones size={15} className="text-teal-500" />
            选择章节
          </h3>
          <div className="flex gap-2 text-xs">
            <button onClick={() => setSelected(new Set(chapters.map((c) => c.id)))} className="text-stone-500 hover:text-stone-900 transition">全选</button>
            <button onClick={() => setSelected(new Set())} className="text-stone-500 hover:text-stone-900 transition">清空</button>
          </div>
        </div>
        {loadingChapters ? (
          <div className="text-xs text-stone-400 py-3">加载章节中…</div>
        ) : chapters.length === 0 ? (
          <div className="text-xs text-stone-400 py-3">这个故事还没有章节。</div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 max-h-40 overflow-y-auto pr-1">
            {chapters.map((ch) => (
              <label
                key={ch.id}
                className={`flex items-center gap-2 rounded-lg border px-2.5 py-2 text-xs cursor-pointer transition select-none ${
                  selected.has(ch.id)
                    ? 'border-teal-300 bg-teal-50/70 text-stone-900'
                    : 'border-stone-200 hover:border-stone-300 text-stone-600'
                }`}
              >
                <input
                  type="checkbox"
                  checked={selected.has(ch.id)}
                  onChange={() => toggle(ch.id)}
                  className="accent-teal-500 w-3.5 h-3.5 shrink-0"
                />
                <span className="truncate">第{ch.chapter_number}章 {ch.title || '未命名'}</span>
              </label>
            ))}
          </div>
        )}
      </section>

      {/* 引擎 + 音色配置 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4 space-y-4">
        <div className="flex flex-wrap items-center gap-4">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-stone-600">TTS 引擎</span>
            <div className="flex rounded-lg border border-stone-200 overflow-hidden">
              <button
                onClick={() => setEngine('edge')}
                className={`px-3 py-1.5 text-xs font-medium transition ${engine === 'edge' ? 'bg-teal-500 text-white' : 'bg-white text-stone-600 hover:bg-stone-50'}`}
              >
                Edge TTS（免费）
              </button>
              <button
                onClick={() => setEngine('minimax')}
                className={`px-3 py-1.5 text-xs font-medium transition ${engine === 'minimax' ? 'bg-teal-500 text-white' : 'bg-white text-stone-600 hover:bg-stone-50'}`}
              >
                MiniMax（付费）
              </button>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-stone-600">旁白音色</span>
            <select
              value={narratorVoice}
              onChange={(e) => setNarratorVoice(e.target.value)}
              className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 bg-white focus:outline-none focus:ring-2 focus:ring-teal-200"
            >
              {voices.map((v) => (
                <option key={v.id} value={v.id}>{v.name}（{v.gender === 'female' ? '女' : '男'}）</option>
              ))}
            </select>
            <button
              onClick={handlePreview}
              disabled={previewing}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-teal-600 border border-teal-200 hover:bg-teal-50 disabled:opacity-50 transition"
            >
              {previewing ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />}
              试听
            </button>
            <audio ref={audioRef} className="hidden" />
          </div>
        </div>

        {/* 角色→音色映射 */}
        <div>
          <div className="text-xs font-medium text-stone-600 mb-2">角色音色映射</div>
          {characterNames.length === 0 ? (
            <p className="text-[11px] text-stone-400">
              未检测到角色设定。可在故事设置中添加角色档案（格式：角色名：描述），或手动添加角色。
            </p>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {characterNames.map((name) => (
                <div key={name} className="flex items-center gap-2 rounded-lg border border-stone-200 px-3 py-2">
                  <span className="text-xs font-medium text-stone-800 w-16 truncate shrink-0">{name}</span>
                  <select
                    value={voiceMap[name] || ''}
                    onChange={(e) => setVoiceMap((prev) => ({ ...prev, [name]: e.target.value }))}
                    className="flex-1 text-xs border border-stone-100 rounded-md px-2 py-1 bg-stone-50/50 focus:outline-none focus:ring-1 focus:ring-teal-200"
                  >
                    {voices.map((v) => (
                      <option key={v.id} value={v.id}>{v.name}（{v.gender === 'female' ? '女' : '男'}）</option>
                    ))}
                  </select>
                  <button onClick={() => removeCharacter(name)} className="text-stone-300 hover:text-red-400 transition shrink-0">
                    <X size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <div className="mt-2 flex items-center gap-2">
            <input
              value={newCharName}
              onChange={(e) => setNewCharName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && addCharacter()}
              placeholder="手动添加角色名…"
              className="text-xs border border-stone-200 rounded-lg px-2.5 py-1.5 w-36 focus:outline-none focus:ring-2 focus:ring-teal-200"
            />
            <button onClick={addCharacter} className="inline-flex items-center gap-1 text-xs text-stone-500 hover:text-stone-900 transition">
              <Plus size={12} /> 添加
            </button>
          </div>
        </div>
      </section>

      {/* 生成按钮 + 状态 */}
      <section className="rounded-xl border border-stone-200/70 bg-white p-4">
        <div className="flex items-center gap-3">
          <button
            onClick={handleGenerate}
            disabled={processing || selected.size === 0}
            className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-lg text-xs font-semibold bg-teal-500 text-white hover:bg-teal-600 disabled:opacity-40 disabled:cursor-not-allowed transition shadow-sm"
          >
            {processing ? <Loader2 size={14} className="animate-spin" /> : <Volume2 size={14} />}
            {processing ? '生成中…' : '生成有声书'}
          </button>
          {processing && <span className="text-xs text-stone-500">{taskMessage}</span>}
          {taskStatus === 'failed' && !processing && (
            <span className="text-xs text-red-500 flex items-center gap-1"><Square size={10} /> {taskMessage}</span>
          )}
        </div>

        {/* 播放器 */}
        {audioUrl && (
          <div className="mt-4 rounded-lg border border-teal-200 bg-teal-50/50 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-teal-700">有声书生成完成</span>
              <a
                href={audioUrl}
                download="有声书.mp3"
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-teal-600 border border-teal-200 bg-white hover:bg-teal-50 transition"
              >
                <Download size={12} /> 下载 MP3
              </a>
            </div>
            <audio controls src={audioUrl} className="w-full h-10" />
          </div>
        )}
      </section>
    </div>
  );
}
