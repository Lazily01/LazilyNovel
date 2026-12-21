/**
 * WritePage 共享类型与常量。
 * 所有内部子组件 import 自这里，主体 WritePage 也共用。
 */
import {
  Box,
  Clock,
  CircleHelp,
  Feather,
  IdCard,
  MapPin,
  PenLine,
  Replace,
  UserRound,
  UsersRound,
} from 'lucide-react';
import type { AIAction } from '../../lib/api';

export type AssistantTab = 'analysis' | 'chat';
export type WriteMode = 'chapter' | 'characters' | 'characterEdit';
export type CharacterRoleType = 'main' | 'secondary';
export type SaveState = 'idle' | 'saving' | 'saved' | 'error' | 'conflict';

export interface AssistantSettingItem {
  title: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
}

export interface CharacterOption {
  id: string;
  name: string;
  roleType: CharacterRoleType;
  gender: '男' | '女' | '未知';
  tag: string;
  personality: string;
  background?: string;
  relationships?: string;
  innerConflict?: string;
  painPoint?: string;
  speechHabit?: string;
  voiceSample?: string;
}

export interface AIButton {
  action: AIAction;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  hint: string;
  needSelection: boolean;
  primary?: boolean;
}

export const LS_INLINE_COMPLETE = 'lazilynovel.inlineComplete';

export const AI_BUTTONS: AIButton[] = [
  { action: 'continue', label: '续写正文', icon: Feather, hint: '按本章目标字数一次写满；可随时停止', needSelection: false, primary: true },
  { action: 'longer', label: '续写情节', icon: PenLine, hint: '选中一段剧情后扩写情节细节', needSelection: true, primary: true },
  { action: 'rewrite', label: '替换', icon: Replace, hint: '在章节中查找并替换文字', needSelection: false },
];

export const ASSISTANT_TABS: { key: AssistantTab; label: string }[] = [
  { key: 'chat', label: 'AI 对话' },
  { key: 'analysis', label: '分析' },
];

export const ASSISTANT_SETTING_ITEMS: AssistantSettingItem[] = [
  { title: '角色', icon: UserRound },
  { title: '背景', icon: IdCard },
  { title: '势力', icon: UsersRound },
  { title: '地点', icon: MapPin },
  { title: '物品', icon: Box },
  { title: '事件', icon: Clock },
  { title: '其他', icon: CircleHelp },
];

export const CHARACTER_OPTIONS: CharacterOption[] = [];
