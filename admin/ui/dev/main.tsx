// The panel without the app, for looking at it (`npm run dev` in modules/admin/ui/, then
// http://localhost:5180). Nothing here is shipped.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, Link, RouterProvider } from 'react-router'
import { Panel, PanelError, type PanelHost } from '../src/index.ts'
import { big } from './big.ts'
import { PretendServer, type PretendModule } from './server.ts'
import { shop } from './shop.ts'
import { wire } from './wire.ts'
import './dev.css'

/** What can go wrong, switched in the browser's console: `panelDev.offline = true`. */
const panelDev = { offline: false, signedOut: false, off: '', lost: false }
Object.assign(window, { panelDev })

function hostOf(base: string, name: string, modules: PretendModule[]): PanelHost {
  const server = new PretendServer(modules)
  async function answer<T>(what: () => T): Promise<T> {
    await new Promise((later) => setTimeout(later, 120))
    if (panelDev.offline) throw new PanelError(0)
    if (panelDev.signedOut) throw new PanelError(401, 'Sign in first.')
    server.off = panelDev.off
    return structuredClone(what())
  }
  // As the server does: a request that comes again with its key is done once.
  const done = new Map<string, unknown>()
  const once = (key: string | undefined, what: () => unknown) => {
    const answered = key !== undefined && done.has(key) ? done.get(key) : what()
    if (key === undefined) return answered
    done.set(key, structuredClone(answered))
    if (panelDev.lost) throw new PanelError(0)
    return answered
  }
  return {
    call: (method, path, body, headers) =>
      answer(() => once(headers?.['Idempotency-Key'], () => server.answer(method, path, body))),
    upload: (path, file) => answer(() => server.photo(path, file)),
    website: { name },
    base,
    links: { app: '/', website: 'https://example.com', page: ({ module }) => (module === 'cms' ? '/' : null) },
    signIn: () => {
      panelDev.signedOut = false
    },
  }
}

const PLACES = [
  { base: '/shop', name: 'Mira’s Pottery (example)', modules: shop, what: 'The mockup’s example shop' },
  { base: '/wire', name: 'Every widget', modules: wire, what: 'fixtures/wire.json' },
  { base: '/big', name: 'A big shop', modules: big, what: '5,000 products, one with 100 rows' },
]

function Start() {
  return (
    <main className="start">
      <h1>The panel, on its own</h1>
      <ul>
        {PLACES.map(({ base, what }) => (
          <li key={base}>
            <Link to={base}>{what}</Link>
          </li>
        ))}
      </ul>
      <p>
        In the console: <code>panelDev.offline = true</code>, <code>panelDev.signedOut = true</code>,{' '}
        <code>panelDev.off = 'shop'</code>, <code>panelDev.lost = true</code> (it is done, but the
        answer doesn’t arrive). A price that is no number is refused, and so is a photo
        over 2 MB.
      </p>
    </main>
  )
}

const router = createBrowserRouter([
  { path: '/', element: <Start /> },
  ...PLACES.map(({ base, name, modules }) => ({
    path: `${base}/*`,
    element: <Panel host={hostOf(base, name, modules)} />,
  })),
])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
