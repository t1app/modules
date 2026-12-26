import { memo } from 'react'
import { Link } from 'react-router'
import { draftKey, useUnsaved } from '../draft/drafts.ts'
import { firstLine } from '../format.ts'
import { useShell } from '../shell/shell.ts'
import { T } from '../texts.ts'
import type { Column, ContentType, Item } from '../wire.ts'
import { bulkActions } from './BulkBar.tsx'
import { Cell } from './Cell.tsx'
import { MoveButtons, useMove } from './MoveButtons.tsx'
import type { PickedRows } from './usePicked.ts'

interface Props {
  module: string
  type: ContentType
  items: Item[]
  picked: PickedRows
  /** The list of the search before, while the new one is on its way: nothing can be done. */
  old: boolean
  movable: boolean
  /** Whether this page has the list's first and last item, which move only one way. */
  ends: { first: boolean; last: boolean }
}

const classOf = ({ kind, minor }: Column) =>
  [(kind === 'number' || kind === 'money') && 'r', kind === 'photo' && 'pic', minor && 'wide']
    .filter(Boolean)
    .join(' ') || undefined

export function Table({ module, type, items, picked, old, movable, ends }: Props) {
  const move = useMove(module, type, items)
  const canPick = type.can.delete || bulkActions(type).length > 0
  const ids = items.map((item) => item.id)
  return (
    <table className="list">
      <thead>
        <tr>
          {canPick && (
            <th className="tick">
              <input
                type="checkbox"
                aria-label={T.selectAll}
                disabled={old}
                checked={ids.every((id) => picked.ids.has(id))}
                onChange={(event) => picked.set(ids, event.target.checked)}
              />
            </th>
          )}
          {type.columns.map((column) => (
            <th key={column.key} className={classOf(column)}>
              {column.label}
            </th>
          ))}
          {movable && (
            <th>
              <span className="unseen">{T.move}</span>
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {items.map((item, index) => (
          <ListRow
            key={item.id}
            module={module}
            type={type}
            item={item}
            picked={canPick ? picked.ids.has(item.id) : null}
            old={old}
            onPick={picked.set}
            onMove={movable ? move : null}
            first={ends.first && index === 0}
            last={ends.last && index === items.length - 1}
          />
        ))}
      </tbody>
    </table>
  )
}

/** So much of a title stays on one line however narrow its column gets: its longest word,
 * but for an address or a code without an end. */
const longestWord = (title: string) =>
  Math.min(10, Math.max(...title.split(/\s/).map((word) => word.length)))

interface RowProps {
  module: string
  type: ContentType
  item: Item
  picked: boolean | null
  old: boolean
  onPick: PickedRows['set']
  onMove: ReturnType<typeof useMove> | null
  first: boolean
  last: boolean
}

const ListRow = memo(function ListRow(props: RowProps) {
  const { module, type, item, picked, old, onPick, onMove, first, last } = props
  const { host, drafts } = useShell()
  const unsaved = useUnsaved(drafts, draftKey(module, type.key, item.id))
  const title = String(item[type.title_field] || T.untitled)
  return (
    <tr>
      {picked !== null && (
        <td className="tick">
          <input
            type="checkbox"
            aria-label={T.select(title)}
            disabled={old}
            checked={picked}
            onChange={(event) => onPick([item.id], event.target.checked)}
          />
        </td>
      )}
      {type.columns.map((column) => {
        const under = column.under ? firstLine(item[column.under]) : ''
        return (
          <td key={column.key} className={classOf(column)}>
            {column.key === type.title_field ? (
              <>
                <Link
                  className="open"
                  style={{ minWidth: `${longestWord(title)}ch` }}
                  to={`${host.base}/${module}/${type.key}/${item.id}`}
                >
                  {title}
                  {under && <span>{under}</span>}
                </Link>
                {unsaved && <span className="pill warn">{T.notSaved}</span>}
              </>
            ) : (
              <>
                <Cell module={module} type={type} column={column} item={item} />
                {under && <span className="under">{under}</span>}
              </>
            )}
          </td>
        )
      })}
      {onMove && (
        <td className="r">
          <MoveButtons id={item.id} title={title} first={first || old} last={last || old} onMove={onMove} />
        </td>
      )}
    </tr>
  )
})
