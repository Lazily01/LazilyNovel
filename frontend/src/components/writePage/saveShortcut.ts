type SaveShortcutEvent = Pick<
  KeyboardEvent,
  'key' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey' | 'repeat'
>;

/** Command+S（macOS）或 Ctrl+S（Windows/Linux）。 */
export function isSaveShortcut(event: SaveShortcutEvent): boolean {
  return !event.repeat
    && !event.altKey
    && !event.shiftKey
    && (event.metaKey || event.ctrlKey)
    && event.key.toLowerCase() === 's';
}
