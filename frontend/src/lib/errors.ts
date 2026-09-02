/**
 * 统一错误消息提取。
 * catch (err) 的 err 是 unknown（tsconfig useUnknownInCatchVariables），
 * 所有 toast / setError 展示错误的地方都走这里，替代散落的 `err as any`。
 */
export function errorMessage(err: unknown, fallback = '未知错误'): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === 'string' && err) return err;
  return fallback;
}
