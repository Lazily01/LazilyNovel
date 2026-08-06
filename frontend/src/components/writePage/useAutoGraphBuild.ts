/**
 * 写完一章自动增量构建图谱 + 顶部进度提示（E4）。
 *
 * 行为：
 * - 切换章节时（performSwitch 切走旧章），如果图谱已构建过，自动增量灌入旧章
 * - 自动构建期间，顶部显示"🔄 正在更新图谱（第 N 章）…"进度条
 * - 完成后变"✅ 图谱已更新"几秒后消失
 * - 失败静默（不阻断写作，但 toast 提示）
 *
 * 设计取舍：
 * - 用真实图谱状态（getGraphStatus）判断"是否构建过"，不依赖 localStorage 标志
 *   （E3 后 PredictionPanel 不再写 graphBuilt localStorage，旧标志不可靠）
 * - 进度提示是"软提示"：不阻塞、不打断，用户可忽略
 * - 失败不重试：增量构建失败用户可手动在设定 Tab 重建
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { buildChapterGraph, getGraphStatus, getTaskStatus } from '../../lib/api/stories';

export interface AutoGraphBuildState {
  /** 是否正在自动构建 */
  building: boolean;
  /** 进度 0-100 */
  progress: number;
  /** 当前消息（如"已获取 3 个有效章节…"） */
  message: string;
  /** 刚完成（用于显示"已更新"几秒） */
  justDone: boolean;
}

export interface AutoGraphBuildActions {
  /** 触发某章节的增量构建（切章时调） */
  triggerChapterBuild: (chapterId: number, chapterLabel?: string) => void;
}

export function useAutoGraphBuild(storyId: number): AutoGraphBuildState & AutoGraphBuildActions {
  const [building, setBuilding] = useState(false);
  const [progress, setProgress] = useState(0);
  const [message, setMessage] = useState('');
  const [justDone, setJustDone] = useState(false);
  const [graphEverBuilt, setGraphEverBuilt] = useState<boolean | null>(null);

  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const doneTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const buildingRef = useRef(false); // 防止并发触发

  // 首次进入查图谱是否已构建过（决定要不要自动增量）
  useEffect(() => {
    let cancelled = false;
    getGraphStatus(storyId)
      .then((s) => {
        if (!cancelled) setGraphEverBuilt(s.built && s.total_entities > 0);
      })
      .catch(() => {
        if (!cancelled) setGraphEverBuilt(false);
      });
    return () => {
      cancelled = true;
    };
  }, [storyId]);

  const stopPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  useEffect(
    () => () => {
      stopPoll();
      if (doneTimerRef.current) clearTimeout(doneTimerRef.current);
    },
    [],
  );

  const triggerChapterBuild = useCallback(
    (chapterId: number, chapterLabel?: string) => {
      // 没构建过 → 不自动增量（用户还没主动建过图谱，别擅自跑）
      if (graphEverBuilt === false) return;
      if (graphEverBuilt === null) return; // 还没查完，保守不触发
      if (buildingRef.current) return; // 已在构建中，跳过

      buildingRef.current = true;
      setBuilding(true);
      setProgress(0);
      setMessage(chapterLabel ? `正在更新作品记忆（${chapterLabel}）…` : '正在更新作品记忆…');
      setJustDone(false);

      buildChapterGraph(storyId, chapterId)
        .then((resp) => {
          if (!resp?.task_id) {
            // 没有 task_id，直接标记完成
            setBuilding(false);
            buildingRef.current = false;
            setJustDone(true);
            doneTimerRef.current = setTimeout(() => setJustDone(false), 3000);
            return;
          }
          // 轮询 task
          stopPoll();
          pollRef.current = setInterval(async () => {
            try {
              const task = await getTaskStatus(resp.task_id as string);
              setProgress(task.progress ?? 0);
              setMessage(task.message || '处理中…');
              if (task.status === 'completed') {
                stopPoll();
                setBuilding(false);
                buildingRef.current = false;
                setJustDone(true);
                if (doneTimerRef.current) clearTimeout(doneTimerRef.current);
                doneTimerRef.current = setTimeout(() => setJustDone(false), 3000);
              } else if (task.status === 'failed') {
                stopPoll();
                setBuilding(false);
                buildingRef.current = false;
                // 失败静默，不 toast 打扰写作
              }
            } catch {
              // 单次轮询失败不致命
            }
          }, 1500);
        })
        .catch(() => {
          // 提交失败静默
          setBuilding(false);
          buildingRef.current = false;
        });
    },
    [storyId, graphEverBuilt],
  );

  return {
    building,
    progress,
    message,
    justDone,
    triggerChapterBuild,
  };
}
