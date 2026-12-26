import { useEffect } from 'react'
import { Link } from 'react-router'
import { T } from '../texts.ts'

export interface Message {
  text: string
  /** Something didn't work: it is read out at once, and stays until it is closed. */
  bad?: boolean
  /** Stays until it is closed. */
  stay?: boolean
  link?: { to: string; label: string }
  action?: { label: string; run: () => void }
}

const SHOWN_MS = 2800

/** One message at the bottom, after something was done. */
export function Toast({ message, onClose }: { message: Message | null; onClose: () => void }) {
  const stays = message?.stay || message?.bad
  useEffect(() => {
    if (!message || stays) return
    const timer = setTimeout(onClose, SHOWN_MS)
    return () => clearTimeout(timer)
  }, [message, stays, onClose])
  const shown = message && (
    <div className="toast">
      <span>
        {message.text}
        {message.link && (
          <>
            {' '}
            <Link to={message.link.to} onClick={onClose}>
              {message.link.label}
            </Link>
          </>
        )}
      </span>
      {message.action && (
        <button
          type="button"
          className="again"
          onClick={() => {
            onClose()
            message.action?.run()
          }}
        >
          {message.action.label}
        </button>
      )}
      {stays && (
        <button type="button" className="x" aria-label={T.close} onClick={onClose}>
          ×
        </button>
      )}
    </div>
  )
  return (
    <>
      <div role="status">{!message?.bad && shown}</div>
      <div role="alert">{message?.bad && shown}</div>
    </>
  )
}

/** What was done, and what the server says one should know about it, which stays. */
export const told = (done: string, notice: string): Message => ({
  text: done && notice ? `${done.replace(/([^.!?])$/, '$1.')} ${notice}` : done || notice,
  stay: Boolean(notice),
})
