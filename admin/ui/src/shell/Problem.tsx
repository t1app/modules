import { Link } from 'react-router'
import { T } from '../texts.ts'

interface Props {
  text: string
  again?: () => void
  link?: { to: string; label: string }
}

/** In place of what can't be shown: why, and what to do. */
export function Problem({ text, again, link }: Props) {
  return (
    <div className="page">
      <div className="box problem" role="alert">
        <p>{text}</p>
        {again && (
          <button type="button" className="btn" onClick={again}>
            {T.tryAgain}
          </button>
        )}
        {link && (
          <Link className="btn" to={link.to}>
            {link.label}
          </Link>
        )}
      </div>
    </div>
  )
}
