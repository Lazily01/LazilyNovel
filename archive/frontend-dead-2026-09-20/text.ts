/**
 * 规划 JSON 的安全文本化：LLM 不保证字段类型——字符串字段可能返回
 * 嵌套对象（如节奏三态 {relaxed, tense, out_of_control}）或数组。
 * 渲染层一律先过 textOf，防止 "Objects are not valid as a React child" 崩溃；
 * 提交建书管线的原始结构不受影响（JSONB 存储允许对象）。
 */
export function textOf(v: unknown): string {
  if (v == null) return '';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) {
    return v.map((item) => textOf(item)).filter(Boolean).join('；');
  }
  if (typeof v === 'object') {
    return Object.values(v as Record<string, unknown>)
      .map((item) => textOf(item))
      .filter(Boolean)
      .join('；');
  }
  return '';
}
