import { typedText } from '../draft/typed.ts'
import type { Draft } from '../draft/drafts.ts'
import { useCopy } from '../widgets/CopyButton.tsx'
import { useShown } from './focusWrong.ts'
import { T } from '../texts.ts'

/** What was typed can't be saved any more: it can be copied, and discarded. */
export function Stranded({ draft, onDiscard }: { draft: Draft; onDiscard: () => void }) {
  const copy = useCopy()
  const box = useShown()
  return (
    <div className="box problem" role="alert" ref={box}>
      <p>{T.stranded}</p>
      <div className="row">
        <button type="button" className="btn" onClick={() => void copy(typedText(draft))}>
          {T.copyTyped}
        </button>
        <button type="button" className="btn" onClick={onDiscard}>
          {T.discard}
        </button>
      </div>
    </div>
  )
}
