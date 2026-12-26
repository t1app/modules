import { useRef, useState } from 'react'
import { useForm } from '../form/scope.ts'
import { useNames } from '../names.ts'
import { moveFocus } from '../focus.ts'
import { T } from '../texts.ts'
import { Chips } from './Chips.tsx'
import { NoneYet } from './NoneYet.tsx'
import { inputProps, type WidgetProps } from './props.ts'

/** Several items of another content type: those chosen, and a list to add from. */
export function RelatedManyWidget(props: WidgetProps) {
  const { field, value, change, name } = props
  const { module, type, id } = useForm()
  const { list, nameOf, none } = useNames(module, field.to)
  const chosen = value as string[]
  const left = list.filter(
    (each) => !chosen.includes(each.id) && (field.to !== type || each.id !== id),
  )
  // The arrow keys go through a closed list one by one, and each step is a change. What they
  // reach waits for Enter or the button; a click adds at once.
  const byKeys = useRef(false)
  const [reached, setReached] = useState('')
  const add = (added: string) => {
    setReached('')
    if (added) change((now) => [...(now as string[]).filter((each) => each !== added), added])
  }
  if (none && !chosen.length) return <NoneYet id={props.id} module={module} type={none} />
  return (
    <>
      <Chips
        items={chosen.map((each) => ({ key: each, name: nameOf(each) }))}
        after={props.id}
        onRemove={(at) => change((now) => (now as string[]).filter((_, index) => index !== at))}
      />
      {left.length > 0 && (
        <div className="row tight">
          <select
            {...inputProps(props)}
            aria-label={T.addTo(name ?? field.label)}
            value={reached}
            onPointerDown={() => (byKeys.current = false)}
            onKeyDown={(event) => {
              byKeys.current = true
              if (event.key === 'Enter' && reached) {
                event.preventDefault()
                add(reached)
              }
            }}
            onChange={(event) =>
              byKeys.current ? setReached(event.target.value) : add(event.target.value)
            }
          >
            <option value="">{T.addChoice}</option>
            {left.map((each) => (
              <option key={each.id} value={each.id}>
                {each.name}
              </option>
            ))}
          </select>
          {reached && (
            <button
              type="button"
              className="btn small"
              onClick={() => {
                add(reached)
                moveFocus(document.getElementById(props.id))
              }}
            >
              {T.addThis}
            </button>
          )}
        </div>
      )}
    </>
  )
}
