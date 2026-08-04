/**
 * 通用写作导出工具。
 *
 * 提供轻量 HTML → Markdown 转换（无外部依赖），
 * 覆盖常见标签：h1-h3 / p / strong / em / hr / ul / ol / blockquote。
 */

/**
 * 简易 HTML → Markdown 转换。
 * 不追求完美覆盖，只处理 Tiptap StarterKit 产出的标签。
 */
export function htmlToMarkdown(html: string): string {
  // 创建临时 DOM 解析
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const lines: string[] = [];

  function walk(node: Node, depth = 0): void {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.textContent ?? '';
      if (text.trim()) lines.push(text);
      return;
    }

    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const el = node as Element;
    const tag = el.tagName.toLowerCase();

    switch (tag) {
      case 'h1':
        lines.push('');
        lines.push(`# ${el.textContent?.trim() ?? ''}`);
        lines.push('');
        break;
      case 'h2':
        lines.push('');
        lines.push(`## ${el.textContent?.trim() ?? ''}`);
        lines.push('');
        break;
      case 'h3':
        lines.push('');
        lines.push(`### ${el.textContent?.trim() ?? ''}`);
        lines.push('');
        break;
      case 'p': {
        const content = inlineMarkdown(el);
        if (content.trim()) lines.push(content);
        else lines.push('');
        break;
      }
      case 'hr':
        lines.push('');
        lines.push('---');
        lines.push('');
        break;
      case 'blockquote':
        lines.push('');
        for (const child of Array.from(el.children)) {
          lines.push(`> ${inlineMarkdown(child)}`);
        }
        lines.push('');
        break;
      case 'ul':
        lines.push('');
        for (const li of Array.from(el.children)) {
          if (li.tagName.toLowerCase() === 'li') {
            lines.push(`${'  '.repeat(depth)}- ${inlineMarkdown(li)}`);
          }
        }
        lines.push('');
        break;
      case 'ol': {
        lines.push('');
        let idx = 1;
        for (const li of Array.from(el.children)) {
          if (li.tagName.toLowerCase() === 'li') {
            lines.push(`${'  '.repeat(depth)}${idx}. ${inlineMarkdown(li)}`);
            idx++;
          }
        }
        lines.push('');
        break;
      }
      default:
        // 未知标签：递归子节点
        for (const child of Array.from(node.childNodes)) {
          walk(child, depth);
        }
        break;
    }
  }

  for (const child of Array.from(doc.body.childNodes)) {
    walk(child);
  }

  return lines.join('\n').replace(/\n{3,}/g, '\n\n').trim() + '\n';
}

/**
 * 处理行内标签（strong / em / code）→ Markdown 语法。
 */
function inlineMarkdown(el: Element): string {
  let result = '';
  for (const child of Array.from(el.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) {
      result += child.textContent ?? '';
    } else if (child.nodeType === Node.ELEMENT_NODE) {
      const childEl = child as Element;
      const tag = childEl.tagName.toLowerCase();
      const inner = inlineMarkdown(childEl);
      switch (tag) {
        case 'strong':
        case 'b':
          result += `**${inner}**`;
          break;
        case 'em':
        case 'i':
          result += `*${inner}*`;
          break;
        case 'code':
          result += `\`${inner}\``;
          break;
        case 'br':
          result += '\n';
          break;
        default:
          result += inner;
          break;
      }
    }
  }
  return result;
}
