/**
 * WritePage 共享类型与常量。
 * 所有内部子组件 import 自这里，主体 WritePage 也共用。
 */
import {
  Box,
  BookOpen,
  Clock,
  CircleHelp,
  Feather,
  GitBranch,
  IdCard,
  ListTree,
  MapPin,
  Network,
  PenLine,
  Replace,
  ShieldCheck,
  UserRound,
  UsersRound,
} from 'lucide-react';
import type { AIAction } from '../../api';

export type AssistantTab = 'analysis' | 'chat';
export type WriteMode = 'chapter' | 'characters' | 'characterEdit';
export type CharacterRoleType = 'main' | 'secondary';
export type SaveState = 'idle' | 'saving' | 'saved' | 'error';

export interface AssistantStudioItem {
  title: string;
  description: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  cardClassName: string;
  iconClassName: string;
  badge?: string;
}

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
  { action: 'continue', label: '续写正文', icon: Feather, hint: '基于当前正文继续写下一段', needSelection: false, primary: true },
  { action: 'longer', label: '续写情节', icon: PenLine, hint: '选中一段剧情后扩写情节细节', needSelection: true, primary: true },
  { action: 'rewrite', label: '替换', icon: Replace, hint: '用新的表达替换选中文字', needSelection: true },
];

export const ASSISTANT_TABS: { key: AssistantTab; label: string }[] = [
  { key: 'chat', label: 'AI 对话' },
  { key: 'analysis', label: '分析' },
];

export const ASSISTANT_STUDIO_ITEMS: AssistantStudioItem[] = [
  // 走向预测 / 角色推演 / 角色访谈 已迁移至顶层「AI 工具」Tab。
  // 一致性检查（D1 杀手 demo）保留在写作页：写完一章立刻能查，是核心写作流程。
  { title: '一致性检查', description: '与已有设定冲突的句子。', icon: ShieldCheck, cardClassName: 'bg-emerald-50 text-emerald-900', iconClassName: 'text-emerald-600', badge: '推荐' },
  { title: '伏笔追踪', description: '追踪未收束的伏笔和悬念。', icon: BookOpen, cardClassName: 'bg-teal-50 text-teal-900', iconClassName: 'text-teal-600' },
  { title: '大纲偏离度', description: '对照预设大纲，提示偏离剧情线。', icon: ListTree, cardClassName: 'bg-amber-50 text-amber-900', iconClassName: 'text-amber-700' },
  { title: '时间线', description: '抽取章节时间节点并顺序排列。', icon: Clock, cardClassName: 'bg-emerald-50 text-emerald-900', iconClassName: 'text-emerald-700' },
  { title: '情节脑图', description: '整理伏笔、冲突与转折结构。', icon: GitBranch, cardClassName: 'bg-fuchsia-50 text-fuchsia-900', iconClassName: 'text-fuchsia-700' },
  { title: '关系网络', description: '整部作品的角色 / 势力 / 地点关系图。', icon: Network, cardClassName: 'bg-indigo-50 text-indigo-900', iconClassName: 'text-indigo-600' },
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
