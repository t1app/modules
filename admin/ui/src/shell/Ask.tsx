import { useEffect, useRef } from 'react'
import { T } from '../texts.ts'
import type { Field } from '../wire.ts'
import { AskFields, type Values } from './AskFields.tsx'

export interface Question {
  title: string
  text?: string
  yes: string
  /** It takes something away. */
  bad?: boolean
  /** What to fill in first (an action's inputs); the answer has their values. */
  fields?: Field[]
  /** With `fields`: as they were sent before, and what the server said is wrong with them. */
  values?: Values
  marks?: Record<string, string>
}

interface Props {
  question: Question | null
  /** With `fields`, yes comes with what was filled in. */
  onAnswer: (yes: boolean, values?: Values) => void
}

const FORM = 'tkp-ask-form'

/** One question before something happens; Escape and the first button say no. */
export function Ask({ question, onAnswer }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (!question) dialog.current?.close()
    else if (!dialog.current?.open) dialog.current?.showModal()
  }, [question])
  const fields = question?.fields?.length ? question.fields : null
  return (
    <dialog
      ref={dialog}
      aria-labelledby="tkp-ask"
      aria-describedby={question?.text ? 'tkp-ask-text' : undefined}
      // A dialog of the page around the panel would take it for a click beside itself.
      onPointerDown={(event) => event.stopPropagation()}
      onCancel={(event) => {
        event.preventDefault()
        onAnswer(false)
      }}
      onClose={() => {
        // Closed by the browser; while it is open, it asks something else already.
        if (!dialog.current?.open) onAnswer(false)
      }}
    >
      {question && (
        <>
          <h2 id="tkp-ask">{question.title}</h2>
          {question.text && <p id="tkp-ask-text">{question.text}</p>}
          {fields && (
            <AskFields
              id={FORM}
              fields={fields}
              values={question.values}
              marks={question.marks}
              onDone={(values) => onAnswer(true, values)}
            />
          )}
          <div className="row">
            <button type="button" className="btn" onClick={() => onAnswer(false)}>
              {fields ? T.cancel : T.keep}
            </button>
            <button
              type={fields ? 'submit' : 'button'}
              form={fields ? FORM : undefined}
              className={`btn ${question.bad ? 'bad' : 'main'}`}
              onClick={fields ? undefined : () => onAnswer(true)}
            >
              {question.yes}
            </button>
          </div>
        </>
      )}
    </dialog>
  )
}
