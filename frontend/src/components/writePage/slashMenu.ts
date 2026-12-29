import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import type { EditorView } from '@tiptap/pm/view';

/** 纯本地、零 token 消耗的 `/` 快捷写作起手菜单。 */
export interface SlashItem {
  key: string;
  label: string;
  hint: string;
  insert: string;
}

export const SLASH_ITEMS: SlashItem[] = [
  { key: 'dialogue', label: '对话交锋', hint: '插入一组带动作的对白起手', insert: '「怎么才来？」\n\n「路上耽搁了。」他把门带上，声音压得很低。' },
  { key: 'scene', label: '环境描写', hint: '插入光、声、气味的手感句', insert: '窗外的天色沉下来，风卷着潮气扑进走廊，灯管嗡嗡响了半声又暗下去。' },
  { key: 'action', label: '动作细节', hint: '插入推进节奏的动作节拍', insert: '她指尖一顿，随即把东西攥进掌心，转身朝着楼梯口快步走去。' },
  { key: 'flashback', label: '回忆插叙', hint: '插入一段简短往事切入', insert: '很多年前也有过这样一个夜晚。那时候他还不知道，有些话一旦说出口就再也收不回来。' },
  { key: 'turn', label: '突发转折', hint: '插入意外事件打破平静', insert: '就在这时候，门外忽然传来三下沉重的敲门声。屋里所有人的动作都停住了。' },
];

export const slashPluginKey = new PluginKey('lazySlashMenu');

interface MenuState {
  open: boolean;
  query: string;
  index: number;
  from: number; // '/' 字符位置
}

function closeMenu(view: EditorView, s: MenuState) {
  const next = { ...s, open: false, query: '', index: 0 };
  view.dispatch(view.state.tr.setMeta(slashPluginKey, next));
  renderDom(view, null);
}

function applyItem(view: EditorView, s: MenuState, item: SlashItem) {
  const to = view.state.selection.from;
  // 删掉 '/' 及其后的过滤词，写入提示文本并选中末尾方便接着写
  view.dispatch(view.state.tr.replaceWith(s.from, to, view.state.schema.text(item.insert)).scrollIntoView());
  closeMenu(view, s);
}

function renderDom(view: EditorView, s: MenuState | null) {
  const prev = document.querySelector('.lazy-slash-menu');
  if (prev) prev.remove();
  if (!s || !s.open) return;

  const filtered = SLASH_ITEMS.filter((it) =>
    !s.query || it.label.includes(s.query) || it.key.includes(s.query.toLowerCase()) || it.hint.includes(s.query),
  );
  if (!filtered.length) {
    closeMenu(view, s);
    return;
  }

  const box = document.createElement('div');
  box.className = 'lazy-slash-menu';
  box.setAttribute('role', 'listbox');
  box.setAttribute('aria-label', '斜杠快捷写作菜单');
  box.style.cssText = 'position:fixed;z-index:80;width:256px;border-radius:12px;background:var(--c-surface,#fdfcf7);border:1px solid var(--c-border,#e6dfcf);box-shadow:0 14px 36px rgba(35,28,18,.16);padding:5px;font-size:13px;';

  filtered.forEach((item, i) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.setAttribute('role', 'option');
    btn.setAttribute('aria-selected', i === s.index ? 'true' : 'false');
    btn.className = 'lazy-slash-item' + (i === s.index ? ' is-active' : '');
    btn.style.cssText = `display:flex;flex-direction:column;align-items:flex-start;gap:2px;width:100%;text-align:left;padding:8px 10px;border:0;border-radius:8px;cursor:pointer;background:${i === s.index ? 'var(--c-brand-faint,#f6efe4)' : 'transparent'};color:var(--c-text,#23211d);`;
    btn.innerHTML = `<span style="font-weight:600;font-size:12.5px">${item.label}</span><span style="font-size:11px;color:var(--c-text-mute,#7a7165)">${item.hint}</span>`;
    btn.onmousedown = (e) => {
      e.preventDefault();
      applyItem(view, s, item);
    };
    box.appendChild(btn);
  });

  try {
    const coords = view.coordsAtPos(Math.max(1, Math.min(view.state.doc.content.size, s.from + 1)));
    box.style.left = `${Math.min(coords.left, window.innerWidth - 272)}px`;
    box.style.top = `${coords.bottom + 6}px`;
  } catch {
    box.style.left = '120px';
    box.style.top = '160px';
  }
  document.body.appendChild(box);
}

export const SlashMenuExtension = Extension.create({
  name: 'lazySlashMenu',
  addProseMirrorPlugins() {
    return [
      new Plugin<MenuState>({
        key: slashPluginKey,
        state: {
          init: () => ({ open: false, query: '', index: 0, from: 0 }),
          apply(tr, value, _oldState, newState) {
            if (tr.getMeta(slashPluginKey)) return tr.getMeta(slashPluginKey);
            if (!value.open) return value;
            // 从 '/' 位置到当前光标提取过滤词；光标退回 '/' 前或跨段则关闭
            const cursor = newState.selection.from;
            if (cursor <= value.from || value.from + 1 > newState.doc.content.size) {
              return { ...value, open: false };
            }
            const text = newState.doc.textBetween(value.from + 1, cursor, '');
            if (/[\s\n，。！？,.!?]/.test(text) || text.length > 12) return { ...value, open: false };
            return { ...value, query: text };
          },
        },
        props: {
          handleKeyDown(view, event) {
            const s = slashPluginKey.getState(view.state);
            if (s?.open) {
              const filtered = SLASH_ITEMS.filter((it) =>
                !s.query || it.label.includes(s.query) || it.key.includes(s.query.toLowerCase()) || it.hint.includes(s.query),
              );
              if (event.key === 'ArrowDown') {
                event.preventDefault();
                view.dispatch(view.state.tr.setMeta(slashPluginKey, { ...s, index: (s.index + 1) % Math.max(1, filtered.length) }));
                renderDom(view, { ...s, index: (s.index + 1) % Math.max(1, filtered.length) });
                return true;
              }
              if (event.key === 'ArrowUp') {
                event.preventDefault();
                const ni = (s.index - 1 + filtered.length) % Math.max(1, filtered.length);
                view.dispatch(view.state.tr.setMeta(slashPluginKey, { ...s, index: ni }));
                renderDom(view, { ...s, index: ni });
                return true;
              }
              if (event.key === 'Enter') {
                event.preventDefault();
                if (filtered[s.index]) applyItem(view, s, filtered[s.index]);
                return true;
              }
              if (event.key === 'Escape') {
                event.preventDefault();
                closeMenu(view, s);
                return true;
              }
            } else if (event.key === '/') {
              // '/' 尚未插入文档，输入后用 requestAnimationFrame 读取真实光标坐标，避免跳到旧位置
              requestAnimationFrame(() => {
                if (!view.dom.isConnected) return;
                const cursor = view.state.selection.from;
                const next: MenuState = { open: true, query: '', index: 0, from: cursor - 1 };
                view.dispatch(view.state.tr.setMeta(slashPluginKey, next));
                renderDom(view, next);
              });
            }
            return false;
          },
        },
        view() {
          return {
            update(v) {
              const s = slashPluginKey.getState(v.state) as MenuState;
              if (s.open) renderDom(v, s);
            },
            destroy() {
              document.querySelector('.lazy-slash-menu')?.remove();
            },
          };
        },
      }),
    ];
  },
});
