import { useCallback, useEffect, useRef } from 'react'
import { Lost, messageOf, pathOf } from '../api.ts'
import { moveFocus } from '../focus.ts'
import { useShell } from '../shell/shell.ts'
import { T } from '../texts.ts'
import type { ContentType, Item } from '../wire.ts'

type Direction = 'up' | 'down'

/** Moves an item one place, and keeps the focus on its button. */
export function useMove(module: string, type: ContentType, items: Item[]) {
  const { api, say } = useShell()
  const busy = useRef(false)
  const movedNow = useRef<{ id: string; direction: Direction } | null>(null)
  useEffect(() => {
    if (movedNow.current) focusMove(movedNow.current)
    movedNow.current = null
  }, [items])
  return useCallback(
    async function move(id: string, title: string, direction: Direction): Promise<void> {
      if (busy.current) return
      busy.current = true
      try {
        await api.act(pathOf(module, type.key, '/move'), { id, direction }, () => true)
        movedNow.current = { id, direction }
        say({ text: direction === 'up' ? T.movedUp(title) : T.movedDown(title) })
      } catch (error) {
        if (error instanceof Lost) {
          const run = () => void move(id, title, direction)
          say({ text: T.maybeDone, bad: true, action: { label: T.tryAgain, run } })
        } else say({ text: messageOf(error, T.goneItem(type.one)), bad: true })
      } finally {
        await api.refresh(module)
        busy.current = false
      }
    },
    [api, say, module, type.key, type.one],
  )
}

/** The button that was pressed, or its neighbour when that one leads nowhere now. */
function focusMove({ id, direction }: { id: string; direction: Direction }): void {
  const buttons = document.querySelectorAll<HTMLButtonElement>(`.tkp [data-move="${id}"]`)
  const [up, down] = buttons
  const wanted = direction === 'up' ? up : down
  const other = direction === 'up' ? down : up
  moveFocus(wanted?.disabled ? other : wanted)
}

interface Props {
  id: string
  title: string
  first: boolean
  last: boolean
  onMove: (id: string, title: string, direction: Direction) => Promise<void>
}

export function MoveButtons({ id, title, first, last, onMove }: Props) {
  return (
    <span className="moves">
      <button
        type="button"
        className="btn small"
        data-move={id}
        aria-label={T.moveUp(title)}
        disabled={first}
        onClick={() => void onMove(id, title, 'up')}
      >
        ↑
      </button>
      <button
        type="button"
        className="btn small"
        data-move={id}
        aria-label={T.moveDown(title)}
        disabled={last}
        onClick={() => void onMove(id, title, 'down')}
      >
        ↓
      </button>
    </span>
  )
}
