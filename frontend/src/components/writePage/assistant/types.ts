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
