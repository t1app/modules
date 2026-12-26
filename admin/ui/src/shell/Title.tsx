import { useEffect, useRef, type ReactNode } from 'react'
import { moveFocus } from '../focus.ts'
import { useShell } from './shell.ts'

/** The page's heading. A reader who has just come here starts at it. */
export function Title({ children }: { children: ReactNode }) {
  const { movedRef } = useShell()
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (movedRef.current) moveFocus(heading.current, { preventScroll: true })
    movedRef.current = false
  }, [movedRef])
  return (
    <h1 ref={heading} tabIndex={-1}>
      {children}
    </h1>
  )
}

/** For when what had the focus is gone. */
export const focusTitle = () =>
  moveFocus(document.querySelector<HTMLElement>('.tkp h1'), { preventScroll: true })
