import { day, firstLine, httpsAddress, money } from '../format.ts'
import { useNames } from '../names.ts'
import { Pill } from '../widgets/Pill.tsx'
import { T } from '../texts.ts'
import type { Column, ContentType, Item } from '../wire.ts'

interface Props {
  module: string
  type: ContentType
  column: Column
  item: Item
}

/** One value in a list. */
export function Cell({ module, type, column, item }: Props) {
  const value = item[column.key]
  const field = type.fields.find((each) => each.key === column.key)
  switch (column.kind) {
    case 'photo':
      return value ? (
        <img className="thumb" src={String(value)} alt="" loading="lazy" />
      ) : (
        <span className="thumb" />
      )
    case 'choice':
      return <Pill choices={field?.choices} value={value} />
    case 'money':
      return money(value, item.currency)
    case 'bool':
      return value ? T.yes : T.no
    case 'date':
    case 'datetime':
      return <span className="date">{day(value)}</span>
    case 'tags':
      return (value as string[]).join(', ')
    case 'related':
      return <Names module={module} to={field?.to} ids={value} />
    case 'link':
      return httpsAddress(value) ?? ''
    default:
      return firstLine(value)
  }
}

function Names({ module, to, ids }: { module: string; to: string | undefined; ids: unknown }) {
  const { nameOf } = useNames(module, to)
  const list = Array.isArray(ids) ? (ids as string[]) : ids ? [String(ids)] : []
  return list.map(nameOf).join(', ')
}
