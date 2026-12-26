import { fromLocalInput, toLocalInput } from '../format.ts'
import { inputProps, type WidgetProps } from './props.ts'

/** A moment, in the reader's own time. */
export function DateTimeWidget(props: WidgetProps) {
  return (
    <input
      type="datetime-local"
      {...inputProps(props)}
      value={toLocalInput(props.value)}
      onChange={(event) => {
        const moment = fromLocalInput(event.target.value)
        props.change(() => moment)
      }}
    />
  )
}
