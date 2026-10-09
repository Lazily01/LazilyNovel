/** AssistantChatPanel 拆分后的共享类型。 */

/** AI 通过工具写入章节的信息（前端用于刷新目录/编辑器与撤销） */
export interface AiWriteInfo {
  action: 'create' | 'append' | 'rewrite' | 'fill' | 'revise';
  chapterId: number;
  chapterNumber: number;
}

export interface ChatQuote {
  /** 选中的原文（用作引用气泡显示）。 */
  text: string;
  /** ProseMirror 位置，用作未来回跳定位（V2）。 */
  from: number;
  to: number;
  /** 用户输入这条消息时（询问按钮按下时）的时间戳，去重用。 */
  capturedAt: number;
}

/** 单条工具调用记录（工作过程卡片） */
export interface ToolStep {
  id: number;
  name: string;
  status: 'running' | 'done' | 'failed';
  message: string;
}

/**
 * 一轮对话产出的「工件」：面板的主角，对话只是手段。
 * chapter=AI 写入的章节（可撤销/在编辑器打开）；report=检测报告（带分数）；
 * draft=疑似正文但未落库（可采用/丢弃）。
 */
export type ChatArtifact =
  | {
      id: number;
      kind: 'chapter';
      action: AiWriteInfo['action'];
      chapterId: number;
      chapterNumber: number;
    }
  | { id: number; kind: 'report'; name: string; score: number | null; report: string }
  | { id: number; kind: 'draft'; text: string; targetChapterNumber?: number; reason?: string };
