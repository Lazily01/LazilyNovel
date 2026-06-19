/**
 * 写作页右侧 AI 助手开关 + 移动端 overlay 状态。
 *
 * 从 WritePage 抽出（D3）：纯 UI 状态，不耦合编辑器/章节，最安全的提取项。
 *
 * 提供：
 * - aiAssistantOpen：桌面端右侧 AI 助手是否展开
 * - mobileAIOpen：移动端浮动 AI 助手 overlay 是否打开
 * - 各自的 toggle 函数
 */
import { useState } from 'react';

export interface AssistantUIState {
  aiAssistantOpen: boolean;
  setAiAssistantOpen: (v: boolean) => void;
  mobileAIOpen: boolean;
  setMobileAIOpen: (v: boolean) => void;
  /** 折叠/展开桌面 AI 助手 */
  toggleAssistant: () => void;
  /** 切换移动端 AI overlay */
  toggleMobile: () => void;
}

export function useAssistantUIState(): AssistantUIState {
  const [aiAssistantOpen, setAiAssistantOpen] = useState(true);
  const [mobileAIOpen, setMobileAIOpen] = useState(false);

  return {
    aiAssistantOpen,
    setAiAssistantOpen,
    mobileAIOpen,
    setMobileAIOpen,
    toggleAssistant: () => setAiAssistantOpen((v) => !v),
    toggleMobile: () => setMobileAIOpen((v) => !v),
  };
}
