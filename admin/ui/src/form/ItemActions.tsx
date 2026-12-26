import { useState } from 'react'
import { fits, useActions } from '../actions.ts'
import { useShell } from '../shell/shell.ts'
import { focusTitle } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import type { Action, ContentType, Done, Item } from '../wire.ts'

interface Props {
  module: string
  type: ContentType
  item: Item
  /** Its form is being saved: one after the other. */
  saving: boolean
  /** It was deleted. */
  onGone: () => void
}

/** The buttons beside an item's name. They act on the item as it is saved. */
export function ItemActions({ module, type, item, saving, onGone }: Props) {
  const { host, placeRef } = useShell()
  const { run, remove } = useActions(module, type)
  const [busy, setBusy] = useState(false)
  const outside = host.links.page?.({ module, type: type.key, id: item.id })
  const title = String(item[type.title_field] || T.untitled)

  // Not `disabled` meanwhile: the question gives the focus back to the button.
  const start = async (what: () => Promise<void>) => {
    if (busy || saving) return
    setBusy(true)
    await what()
    setBusy(false)
  }
  // At the second try the owner may be somewhere else.
  const leave = ({ count }: Done) => {
    if (count && placeRef.current.endsWith(`/${module}/${type.key}/${item.id}`)) onGone()
  }
  const kindOf = ({ main, destructive }: Action) => (main ? 'main' : destructive ? 'bad' : '')
  return (
    <>
      {outside && (
        <a className="btn" href={outside}>
          {T.editInApp}
        </a>
      )}
      {type.actions
        .filter((action) => action.allowed && fits(action, item))
        .map((action) => (
          <button
            key={action.key}
            type="button"
            className={`btn ${kindOf(action)}`}
            aria-disabled={busy || saving}
            onClick={() =>
              void start(() => run(action, [item.id], { onDone: focusTitle }))
            }
          >
            {action.label}
          </button>
        ))}
      {type.can.delete && (
        <button
          type="button"
          className="btn bad"
          aria-disabled={busy || saving}
          onClick={() =>
            void start(() => remove([item.id], title, { onDone: leave }))
          }
        >
          {T.delete}
        </button>
      )}
    </>
  )
}
