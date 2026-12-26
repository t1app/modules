import { useCallback, useEffect, useRef } from 'react'
import { Link, useNavigate } from 'react-router'
import { messageOf, useList } from '../api.ts'
import { draftKey, useUnsaved } from '../draft/drafts.ts'
import { NEW } from '../draft/values.ts'
import { inside } from '../route.ts'
import { DownloadButton } from '../shell/DownloadButton.tsx'
import { usePlace } from '../shell/place.ts'
import { Problem } from '../shell/Problem.tsx'
import { useShell } from '../shell/shell.ts'
import { Title } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import type { ContentType } from '../wire.ts'
import { BulkBar } from './BulkBar.tsx'
import { Pager } from './Pager.tsx'
import { isNarrowed, readQuery, requestOf, writeQuery, type Query } from './query.ts'
import { Table } from './Table.tsx'
import { Tools } from './Tools.tsx'
import { usePicked } from './usePicked.ts'

export function ListPage({ module, type }: { module: string; type: ContentType }) {
  const { host, drafts, placeRef } = useShell()
  const navigate = useNavigate()
  const { location } = usePlace()
  const query = readQuery(type, new URLSearchParams(location.search))
  const list = useList(module, type.key, requestOf(query))
  const picked = usePicked(`${module}/${type.key}`)
  const unsavedNew = useUnsaved(drafts, draftKey(module, type.key, NEW))
  const here = `${host.base}/${module}/${type.key}`

  const latest = useRef(query)
  useEffect(() => {
    latest.current = query
  })
  const change = useCallback(
    (next: Partial<Query>, replace = false) => {
      if (!inside(here, placeRef.current)) return // closed meanwhile
      const search = writeQuery({ ...latest.current, page: 1, ...next }).toString()
      void navigate({ search }, { replace })
    },
    [navigate, here, placeRef],
  )

  // The last page went away with its items: to the one that is the last now.
  const { data } = list
  // Until the new search has its answer, the last one stands here: only to look at.
  const old = list.isPlaceholderData
  const pages = data ? Math.max(1, Math.ceil(data.total / data.per_page)) : 1
  const pastEnd = Boolean(data && !old && !data.items.length && data.total)
  useEffect(() => {
    if (pastEnd) change({ page: pages }, true)
  }, [pastEnd, pages, change])

  const narrowed = isNarrowed(query)
  return (
    <div className="page">
      <div className="row head">
        <Title>{type.many}</Title>
        {type.export && <DownloadButton module={module} type={type.key} label={T.download} />}
        {type.can.add && (
          <Link className="btn main" to={`${here}/${NEW}`}>
            {unsavedNew ? T.openUnsaved(type.one) : T.add(type.one)}
          </Link>
        )}
      </div>
      {type.note && <p className="dim">{type.note}</p>}
      <Tools module={module} type={type} query={query} onChange={change} />
      <BulkBar
        module={module}
        type={type}
        picked={picked}
        shown={data && !old ? data.items : null}
      />
      {list.error && !data ? (
        <Problem text={messageOf(list.error)} again={() => void list.refetch()} />
      ) : (
        <>
          {list.error && (
            <p className="err" role="alert">
              {messageOf(list.error)}
            </p>
          )}
          <div className="tablebox" aria-busy={list.isFetching}>
            {!data ? (
              <p className="nothing late">{T.loading}</p>
            ) : data.items.length ? (
              <Table
                module={module}
                type={type}
                items={data.items}
                picked={picked}
                ends={{ first: data.page === 1, last: data.page >= pages }}
                old={old}
                movable={type.can.move && !narrowed}
              />
            ) : (
              <p className="nothing">
                {narrowed ? T.noMatch : type.empty || T.noneYet(type.many)}
              </p>
            )}
          </div>
          {data && (data.total > 0 || narrowed) && (
            <Pager
              total={data.total}
              narrowed={narrowed}
              page={data.page}
              pages={pages}
              onPage={(page) => change({ page })}
            />
          )}
        </>
      )}
    </div>
  )
}
