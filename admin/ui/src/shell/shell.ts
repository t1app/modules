import { createContext, useContext, type RefObject } from 'react'
import type { Api } from '../api.ts'
import type { Drafts } from '../draft/drafts.ts'
import type { PanelHost } from '../host.ts'
import type { Store } from '../store.ts'
import type { Description } from '../wire.ts'
import type { Question } from './Ask.tsx'
import type { Values } from './AskFields.tsx'
import type { Downloads } from './downloads.ts'
import type { Guard } from './guard.ts'
import type { Message } from './Toast.tsx'

/** What every part of the panel shares. It stays the same object until the host or the
 * description changes. */
export interface Shell {
  host: PanelHost
  api: Api
  description: Description
  drafts: Drafts
  /** The chosen rows of each list, by `<module>/<type>`. */
  picked: Store<Picked>
  downloads: Downloads
  ask: (question: Question) => Promise<boolean>
  /** A question with fields: what was filled in, or null for no. */
  fill: (question: Question) => Promise<Values | null>
  /** One message at the bottom; null takes it away. */
  say: (message: Message | null) => void
  guard: Guard
  /** The page's address now, for what ends later than it began: outside the panel's own while
   * it is closed, and empty once the panel is gone. */
  placeRef: RefObject<string>
  /** The open item whose address has just changed, by a save (useOnOpen.ts). */
  renamedRef: RefObject<string>
  /** Whether the reader has just come from another place in the panel (Title.tsx). */
  movedRef: RefObject<boolean>
}

export type Picked = Readonly<Record<string, ReadonlySet<string>>>

export const ShellContext = createContext<Shell | null>(null)

export function useShell(): Shell {
  const shell = useContext(ShellContext)
  if (!shell) throw new Error('only inside <Panel>')
  return shell
}
