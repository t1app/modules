import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { Navigate, useBlocker, useLocation, useNavigationType } from 'react-router'
import type { Api } from '../api.ts'
import { draftKey, Drafts, useDraft } from '../draft/drafts.ts'
import type { PanelHost } from '../host.ts'
import { ItemPage } from '../form/ItemPage.tsx'
import { StrandedPage } from '../form/StrandedPage.tsx'
import { ListPage } from '../list/ListPage.tsx'
import { ModulePage } from '../module/ModulePage.tsx'
import { inside, itemAt, routeOf, type Route } from '../route.ts'
import { Store, useStore } from '../store.ts'
import { T } from '../texts.ts'
import type { Description } from '../wire.ts'
import { Ask } from './Ask.tsx'
import { Downloads } from './downloads.ts'
import { Guard } from './guard.ts'
import { Menu } from './Menu.tsx'
import { usePlace } from './place.ts'
import { Problem } from './Problem.tsx'
import { Sheet } from './Sheet.tsx'
import { ShellContext, useShell, type Picked, type Shell } from './shell.ts'
import { SignedOut } from './SignedOut.tsx'
import { Toast, type Message } from './Toast.tsx'
import { TopBar } from './TopBar.tsx'
import { useAsk } from './useAsk.ts'

interface Props {
  api: Api
  host: PanelHost
  description: Description
  still: boolean
}

/** The panel once it knows what there is: the top bar, the menu and the place in the address. */
export function Frame({ api, host, description, still }: Props) {
  const { key, pathname, search } = usePlace().location
  const address = useLocation().pathname
  const [menuAt, setMenuAt] = useState<string | null>(null) // open only at this place
  const { question, ask, fill, answer } = useAsk()
  const [message, setMessage] = useState<Message | null>(null)
  const [drafts] = useState(() => new Drafts())
  const [picked] = useState(() => new Store<Picked>({}))
  const [downloads] = useState(() => new Downloads(api, setMessage))
  const [guard] = useState(() => new Guard())
  const movedRef = useRef(false)
  const renamedRef = useRef('')
  const placeRef = useRef(address)
  useLayoutEffect(() => {
    placeRef.current = address
    return () => {
      placeRef.current = '' // gone: an answer that comes later leads nowhere
    }
  }, [address])

  const shell = useMemo<Shell>(
    () => ({
      host,
      api,
      description,
      drafts,
      picked,
      downloads,
      ask,
      fill,
      say: setMessage,
      guard,
      movedRef,
      placeRef,
      renamedRef,
    }),
    [host, api, description, drafts, picked, downloads, ask, fill, guard],
  )
  const route = routeOf(host.base, pathname, description)
  const main = useScroll(movedRef)
  const searches = useSearches(route, search)
  useUnsavedWarnings(shell)
  useEffect(() => downloads.open(), [downloads])
  const isMenuOpen = menuAt === key
  // The page around it has the page's <main>.
  const Main = host.close ? 'div' : 'main'

  return (
    <ShellContext value={shell}>
      <Sheet
        host={host}
        still={still}
        onEscape={() => {
          if (isMenuOpen) setMenuAt(null)
          return isMenuOpen || question !== null
        }}
        around={
          <>
            <Ask question={question} onAnswer={answer} />
            <Toast message={message} onClose={() => setMessage(null)} />
          </>
        }
      >
        <TopBar
          host={host}
          menu={{ isOpen: isMenuOpen, toggle: () => setMenuAt(isMenuOpen ? null : key) }}
        />
        <SignedOut api={api} drafts={drafts} />
        <div className="frame">
          <Menu route={route} open={isMenuOpen} searches={searches} />
          <Main ref={main as RefObject<HTMLDivElement>} className="main">
            <Place route={route} searches={searches} />
          </Main>
        </div>
      </Sheet>
    </ShellContext>
  )
}

function Place({ route, searches }: { route: Route; searches: ReadonlyMap<string, string> }) {
  const { host, description } = useShell()
  const { isOpen } = usePlace()
  switch (route.at) {
    case 'start': {
      const module = description.modules.find((each) => each.types.length)
      if (!module) return <Problem text={T.nothing} />
      if (!isOpen) return null // it would open the panel again
      return <Navigate replace to={`${host.base}/${module.key}/${module.types[0]!.key}`} />
    }
    case 'nowhere':
      return <Nowhere />
    case 'module':
      return <ModulePage key={route.module.key} module={route.module} />
    case 'list': {
      const { module, type } = route
      return <ListPage key={`${module.key}/${type.key}`} module={module.key} type={type} />
    }
    case 'item': {
      const { module, type, id } = route
      const list = `${host.base}/${module.key}/${type.key}`
      return (
        <ItemPage
          key={`${module.key}/${type.key}/${id}`}
          module={module.key}
          type={type}
          id={id}
          list={list + (searches.get(`${module.key}/${type.key}`) ?? '')}
        />
      )
    }
  }
}

/** An address that leads to nothing, unless something was typed there. */
function Nowhere() {
  const { host, drafts } = useShell()
  const { pathname } = usePlace().location
  const { module, type, id } = itemAt(host.base, pathname)
  const draft = useDraft(drafts, draftKey(module, type, id))
  if (draft?.changed) return <StrandedPage module={module} type={type} id={id} draft={draft} />
  return <Problem text={T.gonePlace} link={{ to: host.base, label: T.toStart }} />
}

/** The scrolling part of the page: at the top in a new place, where it was on Back. */
function useScroll(movedRef: Shell['movedRef']) {
  const main = useRef<HTMLElement>(null)
  const { key, pathname } = usePlace().location
  const back = useNavigationType() === 'POP'
  const scrolled = useRef(new Map<string, number>())
  const last = useRef(pathname)
  useLayoutEffect(() => {
    if (last.current === pathname) return
    last.current = pathname
    movedRef.current = true
    if (main.current) main.current.scrollTop = back ? (scrolled.current.get(key) ?? 0) : 0
  }, [pathname, back, key, movedRef])
  useEffect(() => {
    const element = main.current
    const note = () => scrolled.current.set(key, element?.scrollTop ?? 0)
    element?.addEventListener('scroll', note, { passive: true })
    return () => element?.removeEventListener('scroll', note)
  }, [key])
  return main
}

/** Each list's search and filters as they were left, so that coming back finds them. */
function useSearches(route: Route, search: string): ReadonlyMap<string, string> {
  const [searches, setSearches] = useState<ReadonlyMap<string, string>>(new Map())
  const list = route.at === 'list' ? `${route.module.key}/${route.type.key}` : null
  if (list !== null && (searches.get(list) ?? '') !== search) {
    setSearches(new Map(searches).set(list, search))
  }
  return searches
}

/** Asks before what was typed is lost: the browser when the page is closed, the panel when
 * the page around it goes somewhere it isn't kept. */
function useUnsavedWarnings({ drafts, ask, host }: Shell) {
  const { base, keptUnder = base, onUnsaved } = host
  const isUnsaved = useStore(drafts, () => drafts.anyChanged)
  useEffect(() => onUnsaved?.(isUnsaved), [onUnsaved, isUnsaved])
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (drafts.anyChanged) event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [drafts])
  const blocker = useBlocker(
    ({ nextLocation }) => drafts.anyChanged && !inside(keptUnder, nextLocation.pathname),
  )
  useEffect(() => {
    if (blocker.state !== 'blocked') return
    let isAsked = true
    void ask({ title: T.leave, text: T.leaveWhy, yes: T.leaveYes, bad: true }).then((leave) => {
      if (!isAsked) return // asked again
      if (leave) blocker.proceed()
      else blocker.reset()
    })
    return () => {
      isAsked = false
    }
  }, [blocker, ask])
}
