import { useNavigate } from 'react-router'
import type { Draft } from '../draft/drafts.ts'
import { draftKey } from '../draft/drafts.ts'
import { NEW } from '../draft/values.ts'
import { useShell } from '../shell/shell.ts'
import { Title } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import { Form } from './Form.tsx'
import { Stranded } from './Stranded.tsx'

interface Props {
  module: string
  type: string
  id: string
  draft: Draft
}

/** An item with something typed, of a module that was switched off or that this member can't
 * see any more: only to read, from what the panel still knows. */
export function StrandedPage({ module, type, id, draft }: Props) {
  const { drafts, host } = useShell()
  const navigate = useNavigate()
  const title = draft.values[draft.type.title_field]
  const heading = String(title || (id === NEW ? T.newOne(draft.type.one) : T.untitled))
  return (
    <div className="page">
      <Title>{heading}</Title>
      <Stranded
        draft={draft}
        onDiscard={() => {
          drafts.drop([draftKey(module, type, id)])
          void navigate(host.base)
        }}
      />
      <Form
        module={module}
        type={draft.type}
        id={id}
        values={draft.values}
        heading={heading}
        tried={undefined}
        marks={undefined}
        editable={false}
        saving={false}
        onChange={() => {}}
      />
    </div>
  )
}
