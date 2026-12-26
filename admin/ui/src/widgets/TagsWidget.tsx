import { useState } from 'react'
import { useAfterDraw } from '../afterDraw.ts'
import { moveFocus } from '../focus.ts'
import { T } from '../texts.ts'
import { Chips } from './Chips.tsx'
import { inputProps, type WidgetProps } from './props.ts'

/** Short texts, added one by one. Pressing one changes it where it stands, so that what
 * belongs to it stays (the column of the rows below). */
export function TagsWidget(props: WidgetProps) {
  const { id, field, change, name } = props
  const tags = props.value as string[]
  const after = useAfterDraw()
  const [text, setText] = useState('')
  const [renamed, setRenamed] = useState<number | null>(null)
  const places = tags.map((_, index) => index)
  const most = field.max_items ?? Infinity
  const old = renamed === null ? undefined : tags[renamed]

  const done = () => {
    const tag = text.trim()
    setText('')
    setRenamed(null)
    if (old !== undefined) {
      if (tag && !tags.includes(tag)) {
        change((now) => (now as string[]).map((each) => (each === old ? tag : each)), places)
      }
    } else if (tag && !tags.includes(tag)) {
      change((now) => [...(now as string[]), tag], [...places, -1])
    }
  }
  return (
    <>
      <Chips
        items={tags.map((tag) => ({ key: tag, name: tag }))}
        after={id}
        onRename={(index) => {
          setRenamed(index)
          setText(tags[index]!)
          after(() => moveFocus(document.getElementById(id)))
        }}
        onRemove={(at) =>
          change(
            (now) => (now as string[]).filter((_, index) => index !== at),
            places.filter((index) => index !== at),
          )
        }
      />
      {old === undefined && tags.length >= most ? (
        <span className="help" id={id} tabIndex={-1}>
          {T.mostTags(most)}
        </span>
      ) : (
        <input
          type="text"
          {...inputProps(props)}
          aria-label={old === undefined ? T.addTo(name ?? field.label) : T.newName(old)}
          placeholder={T.typeTag}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onBlur={done}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              done()
            } else if (event.key === 'Escape' && old !== undefined) {
              event.preventDefault() // it closes nothing else
              setText('')
              setRenamed(null)
            }
          }}
        />
      )}
    </>
  )
}
