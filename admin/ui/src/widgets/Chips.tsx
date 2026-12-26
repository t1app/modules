import { useRef } from 'react'
import { useAfterDraw } from '../afterDraw.ts'
import { moveFocus } from '../focus.ts'
import { T } from '../texts.ts'

interface Props {
  items: { key: string; name: string }[]
  onRemove: (index: number) => void
  /** With it, a chip's name is a button that changes it. */
  onRename?: (index: number) => void
  /** The id of what gets the focus when the last one was removed. */
  after: string
}

/** Short values side by side, each with a button that removes it. */
export function Chips({ items, onRemove, onRename, after }: Props) {
  const afterDraw = useAfterDraw()
  const list = useRef<HTMLDivElement>(null)
  if (!items.length) return null
  const remove = (index: number) => {
    afterDraw(() => {
      const buttons = list.current?.querySelectorAll<HTMLElement>('[data-remove]')
      const next = buttons?.[Math.min(index, buttons.length - 1)]
      moveFocus(next ?? document.getElementById(after))
    })
    onRemove(index)
  }
  return (
    <div className="chips" ref={list}>
      {items.map(({ key, name }, index) => (
        <span className="chip" key={key}>
          {onRename ? (
            <button
              type="button"
              className="name"
              aria-label={T.rename(name)}
              onClick={() => onRename(index)}
            >
              {name}
            </button>
          ) : (
            name
          )}
          <button
            type="button"
            className="x"
            data-remove
            aria-label={T.removeOne(name)}
            onClick={() => remove(index)}
          >
            ×
          </button>
        </span>
      ))}
    </div>
  )
}
