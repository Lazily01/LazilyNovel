import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    inlineSuggestion: {
      /** 在指定位置展示灰字建议（不传 pos 则用当前光标位置） */
      setInlineSuggestion: (text: string, pos?: number) => ReturnType;
      /** 在已有建议末尾追加（流式）；若未激活则忽略 */
      appendInlineSuggestion: (chunk: string) => ReturnType;
      /** 清空灰字建议 */
      clearInlineSuggestion: () => ReturnType;
      /** 把灰字建议接受成正文 */
      acceptInlineSuggestion: () => ReturnType;
    };
  }
}

interface SuggestionState {
  text: string;
  pos: number;
}

const KEY = new PluginKey<SuggestionState | null>('inlineSuggestion');

const META_SET = 'inlineSuggestion:set';
const META_APPEND = 'inlineSuggestion:append';
const META_CLEAR = 'inlineSuggestion:clear';

export const InlineSuggestion = Extension.create({
  name: 'inlineSuggestion',

  addCommands() {
    return {
      setInlineSuggestion:
        (text, pos) =>
        ({ tr, state, dispatch }) => {
          const target = pos ?? state.selection.from;
          if (dispatch) dispatch(tr.setMeta(KEY, { type: META_SET, text, pos: target }));
          return true;
        },
      appendInlineSuggestion:
        (chunk) =>
        ({ tr, dispatch }) => {
          if (dispatch) dispatch(tr.setMeta(KEY, { type: META_APPEND, chunk }));
          return true;
        },
      clearInlineSuggestion:
        () =>
        ({ tr, dispatch }) => {
          if (dispatch) dispatch(tr.setMeta(KEY, { type: META_CLEAR }));
          return true;
        },
      acceptInlineSuggestion:
        () =>
        ({ tr, state, dispatch }) => {
          const current = KEY.getState(state);
          if (!current || !current.text) return false;
          if (dispatch) {
            const insertAt = current.pos;
            tr.insertText(current.text, insertAt);
            tr.setMeta(KEY, { type: META_CLEAR });
            dispatch(tr);
          }
          return true;
        },
    };
  },

  addKeyboardShortcuts() {
    return {
      // 有建议时 Tab 接受；没建议时让默认行为继续
      Tab: ({ editor }) => {
        const s = KEY.getState(editor.state);
        if (s && s.text) {
          editor.commands.acceptInlineSuggestion();
          return true;
        }
        return false;
      },
      Escape: ({ editor }) => {
        const s = KEY.getState(editor.state);
        if (s && s.text) {
          editor.commands.clearInlineSuggestion();
          return true;
        }
        return false;
      },
    };
  },

  addProseMirrorPlugins() {
    return [
      new Plugin<SuggestionState | null>({
        key: KEY,
        state: {
          init: () => null,
          apply(tr, prev) {
            const meta = tr.getMeta(KEY) as
              | { type: typeof META_SET; text: string; pos: number }
              | { type: typeof META_APPEND; chunk: string }
              | { type: typeof META_CLEAR }
              | undefined;
            if (meta) {
              if (meta.type === META_CLEAR) return null;
              if (meta.type === META_SET) return { text: meta.text, pos: meta.pos };
              if (meta.type === META_APPEND) {
                if (!prev) return prev;
                return { text: prev.text + meta.chunk, pos: prev.pos };
              }
            }
            // 文档变更时直接清掉建议（用户已开始打字/编辑）
            if (tr.docChanged && prev) {
              return null;
            }
            return prev;
          },
        },
        props: {
          decorations(state) {
            const s = KEY.getState(state);
            if (!s || !s.text) return DecorationSet.empty;
            const docSize = state.doc.content.size;
            const safePos = Math.min(Math.max(s.pos, 0), docSize);
            // 使用函数形式 toDOM：每次渲染创建新 DOM 节点，避免跨 re-render 的 insertBefore 报错
            const deco = Decoration.widget(
              safePos,
              () => {
                const span = document.createElement('span');
                span.className = 'ai-inline-suggestion';
                span.textContent = s.text;
                span.setAttribute('aria-hidden', 'true');
                return span;
              },
              {
                side: 1,
                ignoreSelection: true,
                destroy: (node) => {
                  if (node.parentNode) node.parentNode.removeChild(node);
                },
              },
            );
            return DecorationSet.create(state.doc, [deco]);
          },
        },
      }),
    ];
  },
});

export default InlineSuggestion;
