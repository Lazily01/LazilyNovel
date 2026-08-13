/** 设定面板辅助函数。*/

/**
 * Neo4j 存的 attributes 是 JSON 字符串（不是 Map），前端直接 Object.entries
 * 会逐字符拆开。统一解析成对象。
 */
export function parseAttrs(attrs: unknown): Record<string, string> {
  if (typeof attrs === 'string') {
    try {
      const parsed = JSON.parse(attrs);
      return (parsed && typeof parsed === 'object') ? parsed : {};
    } catch {
      return {};
    }
  }
  return (attrs as Record<string, string>) ?? {};
}

export function firstAttribute(attributes: Record<string, string>, keys: string[]) {
  for (const key of keys) {
    const value = attributes[key];
    if (value) return value;
  }
  return '';
}

export function formatAttributeName(value: string) {
  const names: Record<string, string> = {
    role_type: '角色类型',
    personality: '性格',
    motivation: '动机',
    behavior_tendency: '行为倾向',
    current_state: '当前处境',
    status: '状态',
    related_characters: '关联角色',
    impact: '影响',
  };
  return names[value] || value.replaceAll('_', ' ');
}
