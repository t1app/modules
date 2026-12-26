import { useEffect, useRef } from 'react'
import { fits } from '../actions.ts'
import { itemKey, newRequest, pathOf } from '../api.ts'
import { draftKey } from '../draft/drafts.ts'
import { useShell } from '../shell/shell.ts'
import type { ContentType, Item } from '../wire.ts'

/** Runs the type's `on_open` action (a message is read then) once, when the reader opens an
 * item that it fits. `item`: as the server has just answered it, null until then; it is
 * decided at the first one and never again, however the item changes while it is open.
 * Nobody asked for the action, so nobody hears of it when it fails. */
export function useOnOpen(module: string, type: ContentType, item: Item | null): void {
  const { api, renamedRef } = useShell()
  const decided = useRef(false)
  useEffect(() => {
    if (!item || decided.current) return
    decided.current = true
    const place = draftKey(module, type.key, item.id)
    // Its address is new, but the reader had it open already.
    const isRenamed = renamedRef.current === place
    renamedRef.current = ''
    const action = type.actions.find(({ key }) => key === type.on_open)
    if (isRenamed || !action?.allowed || !fits(action, item)) return
    const path = pathOf(module, type.key, `/do/${action.key}`)
    void (async () => {
      try {
        await api.change(newRequest('POST', path, { ids: [item.id] }), () => true)
      } catch {
        return
      }
      void api.again(itemKey(module, type.key, item.id))
      void api.refresh(module)
    })()
  }, [api, renamedRef, module, type, item])
}
