import { Link } from 'react-router'
import { NEW } from '../draft/values.ts'
import { useShell } from '../shell/shell.ts'
import { T } from '../texts.ts'
import type { ContentType } from '../wire.ts'

interface Props {
  id: string
  module: string
  type: ContentType
}

/** In place of a list to choose from that has nothing in it yet. */
export function NoneYet({ id, module, type }: Props) {
  const { host } = useShell()
  return (
    <span className="help" id={id}>
      {type.empty || T.noneYet(type.many)}
      {type.can.add && (
        <>
          {' '}
          <Link to={`${host.base}/${module}/${type.key}/${NEW}`}>{T.add(type.one)}</Link>
        </>
      )}
    </span>
  )
}
