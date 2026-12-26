import { useMemo } from 'react'
import { useShell, type Picked } from '../shell/shell.ts'
import { useStore, type Store } from '../store.ts'

const NONE: ReadonlySet<string> = new Set()

export interface PickedRows {
  ids: ReadonlySet<string>
  set: (ids: string[], on: boolean) => void
  clear: () => void
}

/** The chosen rows of one list. They stay chosen on its other pages and searches. */
export function usePicked(list: string): PickedRows {
  const { picked } = useShell()
  const ids = useStore(picked, (all) => all[list] ?? NONE)
  return useMemo(
    () => ({
      ids,
      set: (some, on) =>
        on ? put(picked, list, [...(picked.get()[list] ?? NONE), ...some]) : unpick(picked, list, some),
      clear: () => put(picked, list, []),
    }),
    [ids, picked, list],
  )
}

const put = (picked: Store<Picked>, list: string, ids: string[]) =>
  picked.set({ ...picked.get(), [list]: new Set(ids) })

/** Takes ids out of a list's chosen ones: they are gone, or were let go. */
export function unpick(picked: Store<Picked>, list: string, ids: string[]): void {
  const now = picked.get()[list]
  if (now && ids.some((id) => now.has(id))) put(picked, list, [...now].filter((id) => !ids.includes(id)))
}

/** An item got another id: it stays chosen by that one. */
export function repick(picked: Store<Picked>, list: string, was: string, id: string): void {
  const now = picked.get()[list]
  if (now?.has(was)) put(picked, list, [...now].map((each) => (each === was ? id : each)))
}
