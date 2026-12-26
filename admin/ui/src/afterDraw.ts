import { useCallback, useLayoutEffect, useRef } from 'react'

/** For moving the focus to what a change draws: `after(run)` just before the change runs
 * `run` once the component is drawn with it. */
export function useAfterDraw(): (run: () => void) => void {
  const next = useRef<(() => void) | null>(null)
  useLayoutEffect(() => {
    const run = next.current
    next.current = null
    run?.()
  })
  return useCallback((run) => {
    next.current = run
  }, [])
}
