import { useForm } from '../form/scope.ts'
import { useNames } from '../names.ts'
import { T } from '../texts.ts'
import { NoneYet } from './NoneYet.tsx'
import { inputProps, type WidgetProps } from './props.ts'

/** One item of another content type, or of its own: then never itself. */
export function RelatedWidget(props: WidgetProps) {
  const { field, value, change } = props
  const { module, type, id } = useForm()
  const { list, nameOf, none } = useNames(module, field.to)
  const others = list.filter((each) => field.to !== type || each.id !== id)
  const chosen = String(value ?? '')
  if (none && !chosen) return <NoneYet id={props.id} module={module} type={none} />
  return (
    <select
      {...inputProps(props)}
      value={chosen}
      onChange={(event) => {
        const next = event.target.value || null
        change(() => next)
      }}
    >
      <option value="">{T.none}</option>
      {chosen && !others.some((each) => each.id === chosen) && (
        <option value={chosen}>{nameOf(chosen)}</option>
      )}
      {others.map((each) => (
        <option key={each.id} value={each.id}>
          {each.name}
        </option>
      ))}
    </select>
  )
}
