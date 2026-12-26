import { useEffect, useRef, type ReactNode } from 'react'
import type { PanelHost } from '../host.ts'
import { usePlace } from './place.ts'

interface Props {
  host: PanelHost
  children: ReactNode
  /** It takes the place of what was there: no movement as it comes. */
  still?: boolean
  /** What is also seen while the panel is closed: its questions and its messages. */
  around?: ReactNode
  /** What Escape closes before the panel; true when it closed something. */
  onEscape?: () => boolean
}

/** The panel's outermost element. Closed, its content is only out of sight, so that nothing in
 * it is lost. */
export function Sheet({ host, children, still, around, onEscape }: Props) {
  const { isOpen } = usePlace()
  const root = useRef<HTMLDivElement>(null)
  useEscape(root, isOpen && host.close ? host.close : null, onEscape)
  return (
    <div ref={root} className={host.close ? 'tkp over' : 'tkp'} data-open={isOpen || undefined}>
      <div className={still ? 'sheet still' : 'sheet'} inert={!isOpen} aria-hidden={!isOpen || undefined}>
        {children}
      </div>
      {around}
    </div>
  )
}

/** Where Escape has a meaning of its own: a list or a calendar the browser opened, a search. */
const USES_ESCAPE = 'select, input[type^="date"], input[type="search"]:not(:placeholder-shown)'
const TYPED_IN = 'input, textarea, select, [contenteditable]'

function useEscape(
  root: { current: HTMLElement | null },
  close: (() => void) | null,
  before?: () => boolean,
): void {
  const latest = useRef({ close, before })
  useEffect(() => {
    latest.current = { close, before }
  })
  const isOn = close !== null
  useEffect(() => {
    if (!isOn) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
      const target = event.target as HTMLElement
      // Typing beside the panel (the chat) is no wish to close it.
      if (target.matches(root.current?.contains(target) ? USES_ESCAPE : TYPED_IN)) return
      if (!latest.current.before?.()) latest.current.close?.()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [isOn, root])
}
