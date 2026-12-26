import { useEffect, useRef } from 'react'
import { moveFocus } from '../focus.ts'

/** Brings a message into view when it appears: the reader may be far below it. */
export function useShown() {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    box.current?.scrollIntoView({ block: 'center' })
  }, [])
  return box
}

/** To the first place of the form that is marked, or else to the message above it. */
export function focusWrong(): void {
  const wrong =
    document.querySelector<HTMLElement>('.tkp [aria-invalid="true"]') ??
    document.querySelector<HTMLElement>('.tkp .photo.wrong [data-do="remove"]') ??
    document.querySelector<HTMLElement>('.tkp .field.wrong :is(input, select, button)')
  moveFocus(wrong)
  const above = document.querySelector('.tkp .page > [role="alert"]')
  ;(wrong ?? above)?.scrollIntoView({ block: 'center' })
}
