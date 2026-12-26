/** Every focus the panel moves by itself goes through here. An answer may come while the reader
 * types beside the panel (in the chat): the focus stays there then. */
export function moveFocus(to: HTMLElement | null | undefined, options?: FocusOptions): void {
  const now = document.activeElement
  if (now && now !== document.body && !now.closest('.tkp')) return
  to?.focus(options)
}
