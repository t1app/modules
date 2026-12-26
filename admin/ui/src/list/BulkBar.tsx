import { useState } from 'react'
import { useActions } from '../actions.ts'
import { MOST_AT_ONCE } from '../api.ts'
import { focusTitle } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import type { ContentType, Item } from '../wire.ts'
import type { PickedRows } from './usePicked.ts'

export const bulkActions = (type: ContentType) =>
  type.actions.filter((action) => action.bulk && action.allowed)

interface Props {
  module: string
  type: ContentType
  picked: PickedRows
  /** What is on this page; null while that isn't known. */
  shown: Item[] | null
}

/** What can be done with the chosen rows. */
export function BulkBar({ module, type, picked, shown }: Props) {
  const { run, remove } = useActions(module, type)
  const [busy, setBusy] = useState(false)
  const ids = [...picked.ids]
  if (!ids.length) return null
  const onPage = new Set(shown?.map((item) => item.id))
  const elsewhere = shown ? ids.filter((id) => !onPage.has(id)).length : 0
  const note = elsewhere ? T.notOnPage(elsewhere) : ''

  const onDone = () => {
    picked.clear()
    focusTitle()
  }
  // Not `disabled` meanwhile: the question gives the focus back to the button.
  const start = async (what: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    await what()
    setBusy(false)
  }
  const tooMany = ids.length > MOST_AT_ONCE
  return (
    <div className="row bulk">
      <span role="status">
        <b>{T.selected(ids.length)}</b> {note}
      </span>
      {tooMany && <span className="err">{T.tooMany(MOST_AT_ONCE)}</span>}
      {bulkActions(type).map((action) => (
        <button
          key={action.key}
          type="button"
          className={`btn small ${action.destructive ? 'bad' : ''}`}
          disabled={tooMany || !shown}
          aria-disabled={busy}
          onClick={() => void start(() => run(action, ids, { bulk: true, note, onDone }))}
        >
          {action.label}
        </button>
      ))}
      {type.can.delete && (
        <button
          type="button"
          className="btn small bad"
          disabled={tooMany || !shown}
          aria-disabled={busy}
          onClick={() => void start(() => remove(ids, '', { note, onDone }))}
        >
          {T.delete}
        </button>
      )}
      <button
        type="button"
        className="btn small"
        onClick={onDone}
      >
        {T.clear}
      </button>
    </div>
  )
}
