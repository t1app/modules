// What the page at /admin gives the panel: the website's own door to its content
// (takeone_admin/api.py). It opens for the session's cookie together with the page's key. The
// website's own scripts run on this host too: the key is kept in memory alone, and nothing that
// they can write (the browser's storage) is believed.
import { PanelError, type PanelHost } from '../src/index.ts'

export const BASE = '/admin'

export interface Told {
  key: string
  api: string
  website: string
  /** The page of the website that the owner came from. */
  from: string
}

/** The whole address of a page of this website; its home page for anything else. */
function pageHere(text: string | null): string {
  const home = `${window.location.origin}/`
  if (!text?.startsWith('/')) return home
  const url = new URL(text, home)
  return url.origin === window.location.origin ? url.href : home
}

/** What the server says to this page, which then forgets it. */
export function told(): Told {
  const take = (name: string) => {
    const meta = document.querySelector<HTMLMetaElement>(`meta[name="tk-${name}"]`)
    meta?.remove()
    return meta?.content ?? ''
  }
  const params = new URLSearchParams(window.location.search)
  const from = pageHere(params.get('from'))
  if (params.has('from')) {
    params.delete('from')
    const rest = params.size ? `?${params}` : ''
    window.history.replaceState(null, '', window.location.pathname + rest)
  }
  return { key: take('admin-key'), api: take('admin-api'), website: take('website'), from }
}

export function hostOf({ key, api, website, from }: Told): PanelHost {
  return {
    call: (method, path, body, headers = {}) =>
      ask(method, path, body === undefined ? undefined : JSON.stringify(body), {
        ...headers,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      }),
    upload: (path, file) => {
      const form = new FormData()
      form.append('file', file)
      return ask('POST', path, form)
    },
    website: { name: website },
    base: BASE,
    links: { website: from, isBack: true },
    asksForFiles: true,
    // The same address: the server sends who isn't signed in to where one does, and back here.
    signIn: () => window.location.reload(),
  }

  async function ask(method: string, path: string, body?: BodyInit, headers: Record<string, string> = {}) {
    let response: Response
    try {
      response = await fetch(api + path, {
        method,
        body,
        headers: { Accept: 'application/json', 'X-Admin-Key': key, ...headers },
        credentials: 'same-origin',
        redirect: 'error',
      })
    } catch {
      throw new PanelError(0)
    }
    if (!response.ok) throw await refusal(response)
    if (response.status === 204) return null
    const [, name] = /^attachment.*filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '') ?? []
    try {
      if (name) return new File([await response.blob()], name, { type: response.headers.get('Content-Type') ?? '' })
      return (await response.json()) as unknown
    } catch {
      throw new PanelError(0) // done, perhaps, but its answer is lost
    }
  }
}

async function refusal(response: Response): Promise<PanelError> {
  try {
    const { error } = (await response.json()) as { error: { message: string; fields?: Record<string, string> } }
    return new PanelError(response.status, error.message, error.fields)
  } catch {
    return new PanelError(response.status)
  }
}
