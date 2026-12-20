/**
 * LLM 输出 JSON 的浏览器端容错提取。
 *
 * 向导流式拿到的是模型原始输出，现实中常见五类问题：
 * 代码围栏包裹、前后说明文字、max_tokens 截断、值内引号的
 * 非法转义（\\" 混用，deepseek 系高发）、尾逗号等宽松语法。
 * 严格 JSON.parse 会直接失败让用户重摇（重新花钱），这里按
 * 后端 app/utils/llm_json.py 同一套管线做浏览器侧兜底。
 */

const VALID_ESCAPES = new Set(['"', '\\', '/', 'b', 'f', 'n', 'r', 't', 'u']);

/** 去掉 markdown 代码围栏（``` / ```json） */
function stripCodeFence(text: string): string {
  const raw = text.trim();
  if (!raw.startsWith('```')) return raw;
  const lines = raw.split('\n');
  if (lines[0].startsWith('```')) lines.shift();
  if (lines.length && lines[lines.length - 1].trim() === '```') lines.pop();
  return lines.join('\n').trim();
}

/** 截取第一个开括号到其配对括号的片段（字符串感知，无视前后说明文字） */
function extractBracketSpan(text: string): string | null {
  let open = '';
  for (const ch of text) {
    if (ch === '{' || ch === '[') {
      open = ch;
      break;
    }
  }
  if (!open) return null;
  const close = open === '{' ? '}' : ']';
  const start = text.indexOf(open);
  let depth = 0;
  let inString = false;
  let escape = false;
  for (let i = start; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      if (escape) escape = false;
      else if (ch === '\\') escape = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') inString = true;
    else if (ch === open) depth++;
    else if (ch === close && --depth === 0) return text.slice(start, i + 1);
  }
  return null;
}

/**
 * 修复字符串内的非法转义与尾逗号：
 * - 字符串内的 `\` 后跟非法转义符 → 丢弃该反斜杠
 * - 字符串外的孤立 `\` → 丢弃
 * - `},]` / `},]` 前的尾逗号 → 删除
 */
function sanitize(text: string): string {
  let out = '';
  let inString = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (!inString) {
      if (ch === '"') inString = true;
      if (ch !== '\\') out += ch;
      continue;
    }
    if (ch === '\\') {
      const next = text[i + 1];
      if (VALID_ESCAPES.has(next)) {
        out += ch + next;
        i++;
      }
      // 非法转义：反斜杠与后续字符一起丢弃
      continue;
    }
    if (ch === '"') inString = false;
    out += ch;
  }
  return out.replace(/,\s*([}\]])/g, '$1');
}

/** 截断兜底：按未闭合的字符串/括号数量补齐收尾 */
function completeTruncated(text: string): string {
  let inString = false;
  let escape = false;
  let lastSig = ''; // 最近一个字符串外的非空白字符
  let keyContext = ''; // 最后一个未闭合字符串开始前的关键字符
  const stack: string[] = [];
  for (const ch of text) {
    if (inString) {
      if (escape) escape = false;
      else if (ch === '\\') escape = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') {
      keyContext = lastSig;
      inString = true;
      lastSig = '"';
    } else if (ch === '{' || ch === '[') {
      stack.push(ch);
      lastSig = ch;
    } else if (ch === '}' || ch === ']') {
      stack.pop();
      lastSig = ch;
    } else if (!/\s/.test(ch)) {
      lastSig = ch;
    }
  }
  let fixed = text;
  if (inString) {
    fixed += '"';
    // 截断在键名位置（前一个关键字符是 { [ ,）→ 补 "键": null
    if (keyContext === '{' || keyContext === '[' || keyContext === ',') {
      fixed += ': null';
    }
  }
  fixed = fixed.replace(/,\s*$/, '').replace(/:\s*$/, '');
  // 尾部悬空的键（有键无值）：{"a" → {"a": null
  fixed = fixed.replace(/([{,[]\s*"(?:\\.|[^"\\])*")\s*$/, '$1: null');
  while (stack.length) fixed += stack.pop() === '{' ? '}' : ']';
  return fixed;
}

/**
 * 从 LLM 输出中尽力提取 JSON；所有层级都失败时抛 Error。
 * 返回值通常是对象或数组，由调用方按业务形状断言。
 */
export function extractJsonLoose(raw: string): unknown {
  const text = stripCodeFence(raw);
  if (!text) throw new Error('空内容');

  const span = extractBracketSpan(text) ?? text;

  // 1) 原样直解（覆盖绝大多数正常输出）
  for (const candidate of [span, sanitize(span), completeTruncated(sanitize(span))]) {
    try {
      return JSON.parse(candidate);
    } catch {
      /* 逐级降级 */
    }
  }
  throw new Error('概要解析失败');
}
