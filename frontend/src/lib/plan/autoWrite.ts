/** 建书后是否要等后台规划任务再自动写首章。
 *
 * 规划里已经有章纲时，首章可以直接写；后台蓝图/补全继续跑，
 * 不能因为蓝图慢就把写作页卡在「正在生成蓝图」。
 */
import type { WizardOutline } from '../../components/homePage/genWizard/types';

export function planHasChapters(outline: Pick<WizardOutline, 'outline'> | null | undefined): boolean {
  return Boolean(
    (outline?.outline ?? []).some((volume) => (volume.chapters?.length ?? 0) > 0),
  );
}

export function shouldWaitForPlanning(
  planningStatus: string | null | undefined,
  planningTaskId: string | null | undefined,
  outline: Pick<WizardOutline, 'outline'> | null | undefined,
): boolean {
  return planningStatus === 'pending' && Boolean(planningTaskId) && !planHasChapters(outline);
}
