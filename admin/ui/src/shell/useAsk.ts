import { useCallback, useRef, useState } from 'react'
import type { Question } from './Ask.tsx'
import type { Values } from './AskFields.tsx'

/** One question at a time: another one in its place answers it with no. `fill` answers what
 * was filled in, or null for no; `ask` only yes or no. */
export function useAsk() {
  const [question, setQuestion] = useState<Question | null>(null)
  const waiting = useRef<((values: Values | null) => void) | null>(null)
  const fill = useCallback(
    (next: Question) =>
      new Promise<Values | null>((resolve) => {
        waiting.current?.(null)
        waiting.current = resolve
        setQuestion(next)
      }),
    [],
  )
  const ask = useCallback(async (next: Question) => (await fill(next)) !== null, [fill])
  const answer = useCallback((yes: boolean, values: Values = {}) => {
    waiting.current?.(yes ? values : null)
    waiting.current = null
    setQuestion(null)
  }, [])
  return { question, ask, fill, answer }
}
