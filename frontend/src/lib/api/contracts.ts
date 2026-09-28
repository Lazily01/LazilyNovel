/**
 * 交付清单（chapter_contract）相关接口。
 *
 * 后端把「这一章要交什么」变成显式清单后逐条核对（零 LLM、不花钱），
 * 这里把它暴露到界面：章节列表上的「未达标」标记 + 「修这一章」按钮。
 * 修复走的是与写章流水线同一份清单与验收判据（只变好才落盘）。
 */
import { request } from './client';

export interface ContractFailure {
  item_id: string;
  /** hard = 硬伤（字数/必备元素缺失等）；style = 风格项（钩子/视角/模板词） */
  severity: string;
  detail: string;
  source?: string;
}

/** 契约核对汇总（后端 chapter_contract.summarize 的形状） */
export interface ContractSummary {
  ok?: boolean;
  total?: number;
  failed?: ContractFailure[];
  /** 未达标项 id（注意：是 id 列表，不是数量） */
  hard_failed?: string[];
  style_failed?: string[];
  line?: string;
}

export interface ContractCheckResult {
  chapter_number: number;
  /** 目录硬门槛是否达标；风格词面信号见 warnings。 */
  ok: boolean;
  /** 客观硬伤，目录的“未达标”标记只依据此项。 */
  failed: ContractFailure[];
  /** 启发式风格信号，须读正文复核，不能当作已证实的未达标。 */
  warnings: ContractFailure[];
  /** 包含风格信号的原始契约结果。 */
  all_ok: boolean;
}

export interface RepairResult {
  ok: boolean;
  changed: boolean;
  plan_reason?: string;
  accept_reason?: string;
  instruction?: string;
  item_ids?: string[];
  error?: string;
  before?: ContractSummary;
  after?: ContractSummary;
}

/** 核对若干章的交付清单（不传章节号则核对全部有正文的章） */
export async function checkContracts(
  storyId: number,
  chapterNumbers?: number[],
): Promise<ContractCheckResult[]> {
  const res = await request<{ chapters: ContractCheckResult[] }>(
    `/api/stories/${storyId}/contract-check`,
    { method: 'POST', body: { chapter_numbers: chapterNumbers ?? null } },
  );
  return res.chapters ?? [];
}

/** 修这一章：按交付清单定向修复（最多一次模型调用；只变好才落盘） */
export async function repairChapter(
  storyId: number,
  chapterNumber: number,
  opts: { dryRun?: boolean } = {},
): Promise<RepairResult> {
  return request<RepairResult>(
    `/api/stories/${storyId}/chapters/${chapterNumber}/repair`,
    { method: 'POST', body: { dry_run: Boolean(opts.dryRun) }, timeoutMs: 300_000 },
  );
}
