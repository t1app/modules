// A type's or a module's data as a file: at once, or prepared first when it is big.
import { messageOf, type Api } from '../api.ts'
import { Store } from '../store.ts'
import { T } from '../texts.ts'
import type { Export } from '../wire.ts'
import type { Message } from './Toast.tsx'

const ASK_AGAIN_MS = 1500
/** How long a file's address stays: Safari reads it only some time after the click. */
export const KEPT_MS = 40_000

/** The paths being downloaded now. */
export class Downloads extends Store<ReadonlySet<string>> {
  #api: Api
  #say: (message: Message) => void
  #open = false

  constructor(api: Api, say: (message: Message) => void) {
    super(new Set())
    this.#api = api
    this.#say = say
  }

  /** While the panel is open; the function it answers ends the waiting. */
  open = (): (() => void) => {
    this.#open = true
    return () => {
      this.#open = false
    }
  }

  start = (module: string, type?: string): Promise<void> =>
    this.#once(exportPath(module, type), async (path) => {
      const answer = await this.#api.call<Blob | Export>('GET', path)
      if (answer instanceof Blob) {
        save(answer, [module, type].filter(Boolean).join('-'))
      } else {
        this.#say({ text: T.preparing, stay: true })
        await this.#prepared(module, answer)
      }
    })

  /** One file of an item, under its own name. */
  file = (path: string, name: string): Promise<void> =>
    this.#once(path, async () => save(new File([await this.#api.call<Blob>('GET', path)], name), name))

  /** One at a time for each path. */
  async #once(path: string, get: (path: string) => Promise<void>): Promise<void> {
    if (this.get().has(path)) return
    this.set(new Set(this.get()).add(path))
    try {
      await get(path)
    } catch (error) {
      if (this.#open) this.#say({ text: messageOf(error), bad: true })
    } finally {
      this.set(new Set([...this.get()].filter((each) => each !== path)))
    }
  }

  async #prepared(module: string, first: Export): Promise<void> {
    let file = first
    while (file.status === 'preparing') {
      await new Promise((later) => setTimeout(later, ASK_AGAIN_MS))
      if (!this.#open) return
      file = await this.#api.call<Export>('GET', `/content/${module}/export/${file.id}`)
    }
    if (file.status === 'ready' && this.#api.host.asksForFiles) {
      save(await this.#api.call<Blob>('GET', `/content/${module}/export/${file.id}/file`), module)
      this.#say({ text: T.done })
      return
    }
    const address = file.status === 'ready' ? safeAddress(file.download) : null
    if (address) {
      follow(address, '')
      this.#say({ text: T.done })
    } else {
      this.#say({ text: file.failure || T.downloadFailed, bad: true })
    }
  }
}

export const exportPath = (module: string, type?: string) =>
  `/content/${module}/${type ? `${type}/` : ''}export`

export const filePath = (module: string, type: string, id: string, file: string) =>
  `/content/${module}/${type}/${id}/files/${file}`

/** An address on this host, or an https one; null for anything else. */
export function safeAddress(given: string | null): string | null {
  if (!given) return null
  try {
    const url = new URL(given, window.location.origin)
    return url.origin === window.location.origin || url.protocol === 'https:' ? url.href : null
  } catch {
    return null
  }
}

/** Hands the browser what was answered as a file to save. */
function save(answer: Blob, name: string): void {
  const address = URL.createObjectURL(answer)
  follow(address, answer instanceof File ? answer.name : name)
  setTimeout(() => URL.revokeObjectURL(address), KEPT_MS)
}

/** Hands the browser a file to save. */
function follow(address: string, name: string): void {
  const link = document.createElement('a')
  link.href = address
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
}
