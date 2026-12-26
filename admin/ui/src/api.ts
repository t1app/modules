// The panel's requests (design §4) and what it remembers of the answers.
import { keepPreviousData, QueryClient, useQuery } from '@tanstack/react-query'
import { asPanelError, PanelError, type Method, type PanelHost } from './host.ts'
import { Store } from './store.ts'
import { T } from './texts.ts'
import type { Description, Item, ListAnswer } from './wire.ts'
import { useShell } from './shell/shell.ts'

export const PER_PAGE = 50
const MOST_PER_PAGE = 200
/** How many items one request may delete or change. */
export const MOST_AT_ONCE = 100

/** After this long, an answer counts as lost. */
export const LONGEST_CHANGE_MS = 60_000
/** The server read what was sent, and refused it. */
const REFUSED = new Set([400, 413, 422])

/** A request that changes something, as it is sent: every time the same. */
export interface ChangeRequest {
  method: 'POST' | 'PATCH'
  path: string
  body: unknown
  /** The server does a request with this key once. */
  key: string
}

export const newRequest = (
  method: ChangeRequest['method'],
  path: string,
  body: unknown,
): ChangeRequest => ({ method, path, body, key: newKey() })

/** 32 random characters of `[A-Za-z0-9_-]`. */
function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(24))
  return btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_')
}

/** What a request changes: its list (`/content/<module>/<type>`), and the items it names; none
 * for the whole list, whose order a move changes. */
function concerns({ path, body }: ChangeRequest): { list: string; ids: string[] } {
  const [, content, module, type, rest = ''] = path.split('/')
  const list = [content, module, type].join('/')
  if (rest === 'move') return { list, ids: [] }
  const { ids } = (body ?? {}) as { ids?: string[] }
  return { list, ids: ids ?? (rest ? [rest] : []) }
}

function concernsSame(one: ChangeRequest, other: ChangeRequest): boolean {
  const [a, b] = [concerns(one), concerns(other)]
  if (a.list !== b.list) return false
  if (!a.ids.length || !b.ids.length) return a.ids.length === b.ids.length
  return a.ids.some((id) => b.ids.includes(id))
}

/** The answer to a change was lost: it may have been done. */
export class Lost extends PanelError {}

export class Api {
  host: PanelHost
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  })
  /** The sign-in has ended: true from a 401 to the next answer. */
  signedOut = new Store(false)

  #lost = new WeakSet<ChangeRequest>()
  /** Deletions, moves and actions whose answer was lost, by what they ask for. */
  #unanswered = new Map<string, ChangeRequest>()

  constructor(host: PanelHost) {
    this.host = host
  }

  use(host: PanelHost): void {
    this.host = host
  }

  call = <R>(
    method: Method,
    path: string,
    body?: unknown,
    headers?: Record<string, string>,
  ): Promise<R> => this.#watch(() => this.host.call(method, path, body, headers), path) as Promise<R>

  /** Sends what changes something. When no answer comes, or one that `isAnswer` can't use,
   * it throws `Lost`: the same request may be sent again, and is done once. */
  change = async <R>(request: ChangeRequest, isAnswer: (answer: unknown) => boolean): Promise<R> => {
    const { method, path, body, key } = request
    const isAgain = this.#lost.has(request)
    let timer: ReturnType<typeof setTimeout> | undefined
    const limit = new Promise<never>((_, refuse) => {
      timer = setTimeout(() => refuse(new PanelError(0)), LONGEST_CHANGE_MS)
    })
    try {
      const asked = this.call<R>(method, path, body, { 'Idempotency-Key': key })
      const answer = await Promise.race([asked, limit])
      if (!isAnswer(answer)) throw new PanelError(0)
      this.#forget(request)
      return answer
    } catch (error) {
      const { status, message } = asPanelError(error)
      // Refused at the second try only when it looked at what was sent: a sign-in that ended
      // since, or a module that was switched off, says nothing about the first.
      const isRefused = isAgain ? REFUSED.has(status) : status >= 400 && status < 500
      if (isRefused) throw error
      this.#lost.add(request)
      throw new Lost(status, message)
    } finally {
      clearTimeout(timer)
    }
  }

  /** Something was done to these items, or to their list: an earlier request about them would
   * only bring back its old answer, so asking for the same is a new wish. */
  #forget(done: ChangeRequest): void {
    for (const [what, request] of this.#unanswered) {
      if (concernsSame(request, done)) this.#unanswered.delete(what)
    }
  }

  /** A deletion, a move or an action. After a lost answer, asking for the same is asking for
   * that one again, until something else is done to its items. */
  act = async <R>(path: string, body: unknown, isAnswer: (answer: unknown) => boolean): Promise<R> => {
    const what = `${path} ${JSON.stringify(body)}`
    const request = this.#unanswered.get(what) ?? newRequest('POST', path, body)
    this.#unanswered.delete(what)
    try {
      return await this.change<R>(request, isAnswer)
    } catch (error) {
      if (error instanceof Lost) this.#unanswered.set(what, request)
      throw error
    }
  }

  upload = <R>(path: string, file: File): Promise<R> =>
    this.#watch(() => this.host.upload(path, file), path) as Promise<R>

  /** Asks again for what may have changed; an answer already on its way is too old. */
  again = async (queryKey: string[]): Promise<void> => {
    await this.queries.cancelQueries({ queryKey })
    await this.queries.invalidateQueries({ queryKey })
  }

  /** An item was deleted: it is asked for again only when somebody opens it. */
  gone = (queryKey: string[]): Promise<void> =>
    this.queries.invalidateQueries({ queryKey, refetchType: 'none' })

  /** Remembers what the server has just answered, whatever older answer comes later. */
  put = async (queryKey: string[], answer: unknown): Promise<void> => {
    await this.queries.cancelQueries({ queryKey })
    this.queries.setQueryData(queryKey, answer)
  }

  /** After something changed in a module: its lists, its names and the menu's numbers. */
  refresh = async (module: string): Promise<void> => {
    await Promise.all([this.again(['lists', module]), this.again(['description'])])
  }

  async #watch(ask: () => Promise<unknown>, path: string): Promise<unknown> {
    try {
      const answer = await ask()
      this.signedOut.set(false)
      return answer
    } catch (thrown) {
      const error = asPanelError(thrown)
      if (error.status === 401) this.signedOut.set(true)
      // Switched off, deleted, or no longer allowed: the menu may be out of date.
      if ((error.status === 403 || error.status === 404) && path !== '/content') {
        void this.queries.invalidateQueries({ queryKey: ['description'] })
      }
      throw error
    }
  }
}

/** Why it didn't work, in words. `gone`: what a 404 means here. */
export function messageOf(thrown: unknown, gone: string = T.gonePlace): string {
  const { status, message } = asPanelError(thrown)
  if (status === 0) return T.offline
  if (status === 401) return T.signedOut
  if (status === 404) return gone
  return message || (status === 403 ? T.forbidden : T.failed)
}

export const isGone = (error: unknown) => error instanceof PanelError && error.status === 404

export const pathOf = (module: string, type: string, rest = '') => `/content/${module}/${type}${rest}`

export function useDescription(api: Api, known?: Description) {
  return useQuery(
    {
      queryKey: ['description'],
      queryFn: () => api.call<Description>('GET', '/content'),
      initialData: known,
      refetchOnWindowFocus: true,
    },
    api.queries,
  )
}

export function useList(module: string, type: string, search: string) {
  const { api } = useShell()
  return useQuery({
    queryKey: ['lists', module, type, 'page', search],
    queryFn: () => api.call<ListAnswer>('GET', pathOf(module, type, `?${search}`)),
    placeholderData: keepPreviousData,
  })
}

/** Every item of a type, for the names of related items. */
export function useAll(module: string, type: string, wanted = true) {
  const { api } = useShell()
  return useQuery({
    queryKey: ['lists', module, type, 'all'],
    enabled: wanted,
    staleTime: 60_000,
    queryFn: async () => {
      const items: Item[] = []
      for (let page = 1; ; page++) {
        const search = `?page=${page}&per_page=${MOST_PER_PAGE}`
        const answer = await api.call<ListAnswer>('GET', pathOf(module, type, search))
        items.push(...answer.items)
        if (!answer.items.length || items.length >= answer.total) return items
      }
    },
  })
}

export function useTotal(module: string, type: string) {
  const { api } = useShell()
  return useQuery({
    queryKey: ['lists', module, type, 'total'],
    queryFn: async () =>
      (await api.call<ListAnswer>('GET', pathOf(module, type, '?page=1&per_page=1'))).total,
  })
}

export const itemKey = (module: string, type: string, id: string) => ['item', module, type, id]

export function useItem(module: string, type: string, id: string, wanted: boolean) {
  const { api } = useShell()
  return useQuery({
    queryKey: itemKey(module, type, id),
    enabled: wanted,
    staleTime: 2_000, // what a save has just answered isn't asked for again
    queryFn: () => api.call<Item>('GET', pathOf(module, type, `/${id}`)),
  })
}
