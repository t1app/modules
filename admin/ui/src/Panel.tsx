import { QueryClientProvider } from '@tanstack/react-query'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Api, messageOf, useDescription } from './api.ts'
import type { PanelHost } from './host.ts'
import { Frame } from './shell/Frame.tsx'
import { PlaceContext, usePanelPlace } from './shell/place.ts'
import { Problem } from './shell/Problem.tsx'
import { Sheet } from './shell/Sheet.tsx'
import { SignedOut } from './shell/SignedOut.tsx'
import { TopBar } from './shell/TopBar.tsx'
import { T } from './texts.ts'
import type { Description } from './wire.ts'
import './styles/panel.css'

interface Props {
  host: PanelHost
  /** Another number each time something may have changed that the panel shows (an assistant is
   * done): it asks again, at once or when it is opened the next time. */
  asOf?: number
  /** What `GET /content` answered to the page around it, if it asked: the panel starts with it
   * and asks again. */
  known?: Description
  /** Something stood in the panel's place until now: it comes without its movement, which would
   * show what is under it once more. */
  still?: boolean
}

/** The content of one website: a menu of its modules' content types, their lists and items,
 * all drawn from what `GET /content` describes. */
export function Panel({ host, asOf = 0, known, still = false }: Props) {
  return <WebsitePanel key={host.base} host={host} asOf={asOf} known={known} still={still} />
}

function WebsitePanel({ host, asOf, known, still }: Props & { asOf: number; still: boolean }) {
  const [api] = useState(() => new Api(host))
  useLayoutEffect(() => {
    api.use(host)
  }, [api, host])
  const place = usePanelPlace(host.base)
  const { data, error, refetch } = useDescription(api, known)
  const [waited] = useState(!known) // another sheet, with "Loading…", was here first
  useAskAgain(api, place.isOpen, asOf)

  return (
    <PlaceContext value={place}>
      {data ? (
        <QueryClientProvider client={api.queries}>
          <Frame api={api} host={host} description={data} still={still || waited} />
        </QueryClientProvider>
      ) : (
        <Sheet host={host} still={still}>
          {host.close && <TopBar host={host} />}
          <SignedOut api={api} />
          <div className="page">
            {error ? (
              <Problem text={messageOf(error)} again={() => void refetch()} />
            ) : (
              <p className="dim late" role="status">
                {T.loading}
              </p>
            )}
          </div>
        </Sheet>
      )}
    </PlaceContext>
  )
}

/** What the panel shows may be old when it is opened again, or once `asOf` changes. */
function useAskAgain(api: Api, isOpen: boolean, asOf: number): void {
  const isOld = useRef(false)
  const seen = useRef(asOf)
  useEffect(() => {
    if (!isOpen || seen.current !== asOf) isOld.current = true
    seen.current = asOf
    if (!isOpen || !isOld.current) return
    isOld.current = false
    void api.queries.invalidateQueries()
  }, [api, isOpen, asOf])
}
