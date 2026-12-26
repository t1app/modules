import { currencySign } from '../format.ts'
import { useForm } from '../form/scope.ts'
import { inputProps, type WidgetProps } from './props.ts'

/** A price, as the text it is typed as: the server reads it. */
export function MoneyWidget(props: WidgetProps) {
  const { currency } = useForm()
  const input = (
    <input
      type="text"
      inputMode="decimal"
      {...inputProps(props)}
      value={String(props.value ?? '')}
      onChange={(event) => {
        const text = event.target.value
        props.change(() => (text.trim() ? text : null))
      }}
    />
  )
  if (props.name) return input // in a row, whose heading has the currency
  return (
    <div className="money">
      <span className="dim">{currencySign(currency)}</span>
      {input}
    </div>
  )
}
