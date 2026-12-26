import { useShown } from './focusWrong.ts'
import { T } from '../texts.ts'

interface Props {
  one: string
  onChoose: (tags: 'mine' | 'server') => void
}

/** The columns changed on the server under what was typed: which ones count? */
export function ChangedElsewhere({ one, onChoose }: Props) {
  const box = useShown()
  return (
    <div className="box problem" ref={box}>
      <p>{T.changedElsewhere(one)}</p>
      <div className="row">
        <button type="button" className="btn" onClick={() => onChoose('mine')}>
          {T.keepMine}
        </button>
        <button type="button" className="btn" onClick={() => onChoose('server')}>
          {T.takeNew}
        </button>
      </div>
    </div>
  )
}
