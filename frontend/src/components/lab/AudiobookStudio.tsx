/**
 * 有声书（实验室）：选章节 → 分派角色音色 → 整本生成 → 播放 / 下载。
 *
 * 后端：split_dialogue（LLM 拆分旁白/角色对白）→ 按 voice_map 逐段 TTS → 拼接 mp3。
 * 不填角色时 LLM 自行识别说话人，全部用旁白音色；填了角色名则可一角色一音色。
 */
import { useEffect, useRef, useState } from 'react';
import { Download, Headphones, Loader2, Play, Square } from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import { listStories, type Story } from '../../lib/api/stories';
import { listChapters, type Chapter } from '../../lib/api/chapters';
import {
  getVoices,
  previewTTS,
  startAudiobook,
  getAudiobookStatus,
  type TTSVoice,
} from '../../lib/api/audio';
import StoryPicker from './StoryPicker';

interface Props {
  onBack: () => void;
}

const PREVIEW_TEXT = '雨停之后，他推开门，走进了那条熟悉又陌生的巷子。';

export default function AudiobookStudio({ onBack }: Props) {
  const [stories, setStories] = useState<Story[]>([]);
  const [storyId, setStoryId] = useState<number | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());

  const [voices, setVoices] = useState<TTSVoice[]>([]);
  const [narratorVoice, setNarratorVoice] = useState('');
  const [charNames, setCharNames] = useState('');
  const [voiceMap, setVoiceMap] = useState<Record<string, string>>({});

  const [previewing, setPreviewing] = useState<string | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  const [taskId, setTaskId] = useState<string | null>(null);
  const [status, setStatus] = useState<string>('');
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);

  useEffect(() => {
    listStories().then(setStories).catch(() => toast.error('加载作品列表失败'));
    getVoices()
      .then((res) => {
        setVoices(res.voices);
        if (res.voices.length > 0) setNarratorVoice(res.voices[0].id);
      })
      .catch(() => toast.error('加载音色列表失败，请检查 API 配置'));
    return () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
      previewAudioRef.current?.pause();
    };
  }, []);

  useEffect(() => {
    if (!storyId) return;
    setSelected(new Set());
    setTaskId(null);
    setAudioUrl(null);
    listChapters(storyId).then(setChapters).catch(() => toast.error('加载章节列表失败'));
  }, [storyId]);

  // 角色名变化：重建 voice_map（保留已分配的音色）
  const handleCharNames = (raw: string) => {
    setCharNames(raw);
    const names = raw.split(/[,，、\s]+/).map((s) => s.trim()).filter(Boolean);
    setVoiceMap((prev) => {
      const next: Record<string, string> = {};
      for (const n of names) next[n] = prev[n] ?? '';
      return next;
    });
  };

  const toggleChapter = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAll = () => {
    setSelected((prev) => {
      if (prev.size === chapters.length) return new Set();
      return new Set(chapters.map((c) => c.id));
    });
  };

  const handlePreview = async (voiceId: string) => {
    if (!voiceId) return;
    setPreviewing(voiceId);
    try {
      const url = await previewTTS(PREVIEW_TEXT, voiceId);
      // 先停掉上一次并回收其 blob URL（onended 里回收会导致再次播放失效）
      previewAudioRef.current?.pause();
      const prevUrl = previewAudioRef.current?.src;
      if (prevUrl?.startsWith('blob:')) URL.revokeObjectURL(prevUrl);
      const audio = new Audio(url);
      previewAudioRef.current = audio;
      await audio.play();
    } catch (err) {
      toast.error(errorMessage(err, '试听失败'));
    } finally {
      setPreviewing(null);
    }
  };

  const handleGenerate = async () => {
    if (!storyId || selected.size === 0) return;
    setTaskId(null);
    setAudioUrl(null);
    setStatus('任务已启动…');
    try {
      const res = await startAudiobook(storyId, {
        chapter_ids: [...selected].sort((a, b) => a - b),
        voice_map: voiceMap,
        narrator_voice: narratorVoice,
      });
      setTaskId(res.task_id);
      setStatus(res.message);
      pollRef.current = window.setInterval(async () => {
        try {
          const st = await getAudiobookStatus(storyId, res.task_id);
          setStatus(st.message);
          if (st.status === 'completed') {
            if (pollRef.current) window.clearInterval(pollRef.current);
            setAudioUrl(st.audio_url);
            toast.success('有声书生成完成');
          } else if (st.status === 'failed') {
            if (pollRef.current) window.clearInterval(pollRef.current);
            toast.error(`生成失败：${st.message}`);
          }
        } catch {
          // 任务在进程重启后丢失：停止轮询
          if (pollRef.current) window.clearInterval(pollRef.current);
          setStatus('任务状态丢失（后端可能已重启），请重新生成');
        }
      }, 3000);
    } catch (err) {
      toast.error(errorMessage(err, '启动失败'));
    }
  };

  const charList = charNames.split(/[,，、\s]+/).map((s) => s.trim()).filter(Boolean);
  const generating = taskId != null && audioUrl == null;

  return (
    <div className="lab-studio">
      <div className="lab-studio-bar">
        <button className="lab-back" onClick={onBack}>← 实验室</button>
        <div className="lab-studio-title">
          <span className="lab-studio-name">有声书</span>
          <span className="lab-studio-note">每个角色一个音色，旁白一个音色</span>
        </div>
        <div className="lab-studio-actions">
          <StoryPicker stories={stories} value={storyId} onChange={setStoryId} placeholder="选一部作品" />
          <button
            className="lab-btn lab-btn-primary"
            onClick={handleGenerate}
            disabled={!storyId || selected.size === 0 || generating}
          >
            <Headphones size={13} />
            {generating ? '生成中…' : `生成有声书（${selected.size} 章）`}
          </button>
        </div>
      </div>

      <div className="lab-studio-body lab-studio-split">
        {/* 左：章节选择 */}
        <div className="lab-pane">
          <div className="lab-pane-head">
            <span className="lab-pane-title">章节</span>
            <button className="lab-link" onClick={toggleAll} disabled={chapters.length === 0}>
              {selected.size === chapters.length && chapters.length > 0 ? '取消全选' : '全选'}
            </button>
          </div>
          <div className="lab-chapter-list">
            {chapters.length === 0 && <p className="lab-blank-sub">选作品后列出章节</p>}
            {chapters.map((c) => (
              <label key={c.id} className="lab-chapter-item">
                <input type="checkbox" checked={selected.has(c.id)} onChange={() => toggleChapter(c.id)} />
                <span className="lab-chapter-no">第 {c.chapter_number} 章</span>
                <span className="lab-chapter-title">{c.title ?? ''}</span>
              </label>
            ))}
          </div>
        </div>

        {/* 右：音色配置 + 结果 */}
        <div className="lab-pane">
          <div className="lab-pane-head">
            <span className="lab-pane-title">音色分派</span>
          </div>
          <div className="lab-pane-scroll">
            <div className="lab-voice-row">
              <span className="lab-voice-role">旁白</span>
              <select className="lab-select" value={narratorVoice} onChange={(e) => setNarratorVoice(e.target.value)}>
                {voices.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name}（{v.gender === 'female' ? '女' : v.gender === 'male' ? '男' : v.gender}）
                  </option>
                ))}
              </select>
              <button className="lab-btn" onClick={() => handlePreview(narratorVoice)} disabled={previewing === narratorVoice}>
                {previewing === narratorVoice ? <Loader2 size={12} className="lab-spin" /> : <Play size={12} />}
                试听
              </button>
            </div>

            <div className="lab-voice-row lab-voice-row-top">
              <span className="lab-voice-role">角色</span>
              <input
                className="lab-input"
                placeholder="输入角色名，逗号分隔（留空则由 AI 自行识别）"
                value={charNames}
                onChange={(e) => handleCharNames(e.target.value)}
              />
            </div>
            {charList.map((name) => (
              <div key={name} className="lab-voice-row">
                <span className="lab-voice-role">{name}</span>
                <select
                  className="lab-select"
                  value={voiceMap[name] ?? ''}
                  onChange={(e) => setVoiceMap((m) => ({ ...m, [name]: e.target.value }))}
                >
                  <option value="">（同旁白）</option>
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.name}（{v.gender === 'female' ? '女' : v.gender === 'male' ? '男' : v.gender}）
                    </option>
                  ))}
                </select>
                <button
                  className="lab-btn"
                  onClick={() => voiceMap[name] && handlePreview(voiceMap[name])}
                  disabled={!voiceMap[name] || previewing === voiceMap[name]}
                >
                  {previewing === voiceMap[name] ? <Loader2 size={12} className="lab-spin" /> : <Play size={12} />}
                  试听
                </button>
              </div>
            ))}

            {/* 结果 */}
            {status && (
              <div className="lab-audio-result">
                <div className="lab-audio-status">
                  {generating && <Loader2 size={13} className="lab-spin" />}
                  <span>{status}</span>
                  {generating && taskId && (
                    <button
                      className="lab-btn lab-btn-danger"
                      onClick={() => {
                        if (pollRef.current) window.clearInterval(pollRef.current);
                        setTaskId(null);
                        setStatus('已停止等待（后端任务继续运行，重新生成会自动附着）');
                      }}
                    >
                      <Square size={10} /> 停止等待
                    </button>
                  )}
                </div>
                {audioUrl && (
                  <div className="lab-audio-player">
                    <audio controls src={audioUrl} className="lab-audio" />
                    <a className="lab-btn" href={audioUrl} download>
                      <Download size={13} /> 下载 mp3
                    </a>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
