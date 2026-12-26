import { Link } from 'react-router'
import { useStore } from '../store.ts'
import { isOneThing, type Route } from '../route.ts'
import { NEW } from '../draft/values.ts'
import { T } from '../texts.ts'
import type { ContentType, Module } from '../wire.ts'
import { useShell } from './shell.ts'

export const MENU_ID = 'tkp-menu'

interface Props {
  route: Route
  open: boolean
  searches: ReadonlyMap<string, string>
}

export function Menu({ route, open, searches }: Props) {
  const { host, description, drafts } = useShell()
  const module = 'module' in route ? route.module.key : ''
  const type = 'type' in route ? route.type.key : ''

  const entry = (of: Module, { key, many, attention }: ContentType) => (
    <Link
      key={key}
      className="entry"
      to={`${host.base}/${of.key}/${key}${searches.get(`${of.key}/${key}`) ?? ''}`}
      aria-current={of.key === module && key === type ? 'page' : undefined}
    >
      {many}{' '}
      {attention > 0 && (
        <span className="count num">
          {attention}{' '}
          <span className="unseen">{T.waiting}</span>
        </span>
      )}
    </Link>
  )
  // What was typed where nothing leads any more: a module that is off, a right that is lost.
  const stranded = useStore(drafts, (all) =>
    [...all]
      .filter(([key, draft]) => {
        const [of, one, id] = key.split('/')
        const found = description.modules
          .find((each) => each.key === of)
          ?.types.find((each) => each.key === one)
        return draft.changed && (!found || (id === NEW && !found.can.add))
      })
      .map(([key, { type: one, values }]) => `${key} ${values[one.title_field] || T.newOne(one.one)}`)
      .join('\n'),
  )
  return (
    <nav id={MENU_ID} className={open ? 'shown' : undefined} aria-label={T.menuName}>
      {description.modules.map((each) =>
        isOneThing(each) ? (
          <div key={each.key}>{entry(each, each.types[0]!)}</div>
        ) : (
          <div key={each.key}>
            <Link
              className="of"
              to={`${host.base}/${each.key}`}
              aria-current={each.key === module && !type ? 'page' : undefined}
            >
              {each.title}
            </Link>
            {each.types.map((one) => entry(each, one))}
          </div>
        ),
      )}
      {stranded && (
        <div>
          <span className="of">{T.notSaved}</span>
          {stranded.split('\n').map((line) => {
            const [key, ...name] = line.split(' ')
            return (
              <Link key={key} className="entry" to={`${host.base}/${key}`}>
                {name.join(' ')}
              </Link>
            )
          })}
        </div>
      )}
    </nav>
  )
}
