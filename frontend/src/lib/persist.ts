/**
 * localStorage 统一读写入口。
 *
 * - 所有 key 集中在 LS_KEYS；字符串与历史版本完全一致（只收敛定义位置，不改值，
 *   避免老用户升级后丢数据）。
 * - 读写统一走 lsGetString / lsSetString / lsRemove / lsGetJSON / lsSetJSON，
 *   内部 try/catch：隐私模式 / 配额溢出不再向调用方抛错。
 * - 需要区分「缺失」与「JSON 损坏」的场景（如草稿恢复）用 lsGetString + 调用方解析。
 */

export const LS_KEYS = {
  /** 全局皮肤（'light' | 'sepia' | 'dark'） */
  skin: 'lazilynovel.skin',
  /** 写作页专注模式开关（'1' / '0'） */
  focusMode: 'lazilynovel.focusMode',
  /** 进入写作页后由 AI 对话自动发送的首章/首集生成任务 */
  pendingChatGen: 'lazilynovel.pendingChatGen',
  /** 填表建书后待展示的后台规划任务（该入口不自动开写，只展示进度） */
  pendingPlanning: 'lazilynovel.pendingPlanning',
  /** 建书后由服务端 TaskManager 驱动的后台连写前 N 章任务 */
  pendingBatchWrite: 'lazilynovel.pendingBatchWrite',
  /** 市场拆解草稿（拆解中 / 待拍板 / 候选已生成待建书） */
  marketDraft: 'lazilynovel.marketDraft',
  /** 建书向导草稿（表单值 + 大纲 / 短剧骨架） */
  genWizardDraft: 'lazilynovel.genWizardDraft',
  /** 建书向导规划的云存档 id（确认建书后标记 created 用） */
  genWizardDraftId: 'lazilynovel.genWizardDraftId',
  /** 任务中心「完成」记录（保留最近 5 条） */
  taskDone: 'lazilynovel.taskDone',
  /** 编辑器智能补全开关（'1' / '0'） */
  inlineComplete: 'lazilynovel.inlineComplete',
  /** 上次打开的作品 / 章节（下次启动自动恢复） */
  currentStoryId: 'lazilynovel.currentStoryId',
  currentChapterId: 'lazilynovel.currentChapterId',
  /** 已废弃：被 currentChapterId 取代；仅保留用于旧数据清理 */
  currentChapterIdx: 'lazilynovel.currentChapterIdx',
  /** 作品分析子应用：访问过的可视化 Tab（历史 key 无统一前缀，保持原样） */
  analysisTabsVisited: 'lazilynovel-analysis-tabs-visited',
} as const;

/** 角色面板本地草稿（历史 key 无 lazilynovel 前缀，保持原样避免丢数据）。 */
export function charactersKey(storyId: number): string {
  return `characters:${storyId}`;
}

/** 读原始字符串；存储不可用时返回 null。 */
export function lsGetString(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** 写原始字符串；配额溢出 / 隐私模式下静默失败。 */
export function lsSetString(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // ignore
  }
}

export function lsRemove(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

/** 读 JSON；缺失或损坏都返回 null。 */
export function lsGetJSON<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

/** 写 JSON；配额溢出 / 隐私模式下静默失败。 */
export function lsSetJSON(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // ignore
  }
}
