// What the page around the panel gives it. The panel reaches the server, the website and the
// sign-in only through this.

export type Method = 'GET' | 'POST' | 'PATCH'

export interface PanelHost {
  /** Asks the website's API. `path` starts with `/content`; `body` goes as JSON. Answers the
   * JSON, null when there is no body (204), or a `File` when the answer is one (a download;
   * its name from Content-Disposition). Anything but a success throws a `PanelError`. On a
   * 401 it must not leave the page: the panel says so, and what was typed stays.
   *
   * `headers` must be sent, too. Whatever changes something carries `Idempotency-Key`: the
   * server does a request that comes again with its key once, and gives the first answer
   * again. So a request whose answer was lost, or can't be read, must throw with status 0
   * or the server's own (502): the panel sends it again as it was. */
  call: (
    method: Method,
    path: string,
    body?: unknown,
    headers?: Record<string, string>,
  ) => Promise<unknown>
  /** Posts one photo as the part `file` of a form; answers `{media, url}`. Throws like `call`. */
  upload: (path: string, file: File) => Promise<unknown>
  website: { name: string }
  /** Where the panel is mounted, as the router around it writes addresses, with no slash at
   * the end: `/sites/salon/content`. It must be a data router (createBrowserRouter). */
  base: string
  links: {
    /** Back to the app: a whole address (`/app/sites/salon/`). Without it the panel stands for
     * itself, under the website's own name. */
    app?: string
    /** The live website: a whole address, or a path on this host that leads there. */
    website: string
    /** The owner came from there: the link says so, and stays in this tab. */
    isBack?: boolean
    /** Where an item is edited outside the panel; null: nowhere. */
    page?: (item: { module: string; type: string; id: string }) => string | null
  }
  /** Goes to the sign-in, and back here afterwards. */
  signIn: () => void
  /** Leads away from `base`, for a panel that lies over another page: its top bar has a
   * "Close" then, and only what is needed there, and Escape closes it too. */
  close?: () => void
  /** The addresses below which the page keeps the panel, closed outside `base`: what was typed
   * stays, and only leaving them asks first. Without it, `base`. */
  keptUnder?: string
  /** A download that was prepared must be asked for with `call`, as anything else: its address
   * alone opens nothing. */
  asksForFiles?: boolean
  /** Something typed isn't saved yet, or everything is. */
  onUnsaved?: (isUnsaved: boolean) => void
}

/** A refusal or a failure of the server. `status` 0: it couldn't be reached. */
export class PanelError extends Error {
  status: number
  fields: Record<string, string>

  constructor(status: number, message = '', fields: Record<string, string> = {}) {
    super(message)
    this.name = 'PanelError'
    this.status = status
    this.fields = fields
  }
}

/** Whatever was thrown, as a PanelError: a host's own error class counts by its `status`. */
export function asPanelError(error: unknown): PanelError {
  if (error instanceof PanelError) return error
  const { status, message, fields } = (error ?? {}) as Partial<PanelError>
  return typeof status === 'number' ? new PanelError(status, message, fields) : new PanelError(0)
}
