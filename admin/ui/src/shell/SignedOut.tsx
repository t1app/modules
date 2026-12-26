import type { Api } from '../api.ts'
import type { Drafts } from '../draft/drafts.ts'
import { useStore } from '../store.ts'
import { T } from '../texts.ts'

/** Across the top once the sign-in has ended, until the server answers again. */
export function SignedOut({ api, drafts }: { api: Api; drafts?: Drafts }) {
  const signedOut = useStore(api.signedOut, (now) => now)
  return (
    <div role="alert">
      {signedOut && (
        <div className="signed-out">
          <span>{drafts?.anyChanged ? T.signedOutUnsaved : T.signedOut}</span>
          <button type="button" className="btn small main" onClick={() => api.host.signIn()}>
            {T.signIn}
          </button>
        </div>
      )}
    </div>
  )
}
