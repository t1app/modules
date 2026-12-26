import { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { Link, useNavigate } from 'react-router'
import { isGone, itemKey, messageOf, useItem } from '../api.ts'
import { draftKey, useDraft } from '../draft/drafts.ts'
import { NEW, newItem } from '../draft/values.ts'
import { unpick } from '../list/usePicked.ts'
import { Problem } from '../shell/Problem.tsx'
import { useShell } from '../shell/shell.ts'
import { focusTitle, Title } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import type { ContentType } from '../wire.ts'
import { ChangedElsewhere } from './ChangedElsewhere.tsx'
import { focusWrong } from './focusWrong.ts'
import { Form, type FormChange } from './Form.tsx'
import { ItemActions } from './ItemActions.tsx'
import { SaveBar } from './SaveBar.tsx'
import { Stranded } from './Stranded.tsx'
import { useOnOpen } from './useOnOpen.ts'
import { useSave } from './useSave.ts'

interface Props {
  module: string
  type: ContentType
  id: string
  /** The list's address, as it was left. */
  list: string
}

/** One item: its form, or its values where they can't be changed. */
export function ItemPage({ module, type, id, list }: Props) {
  const { api, drafts, picked } = useShell()
  const navigate = useNavigate()
  const isNew = id === NEW
  const key = draftKey(module, type.key, id)
  const draft = useDraft(drafts, key)
  const { data, error, isFetching, refetch } = useItem(module, type.key, id, !isNew)
  const fresh = useMemo(() => (isNew ? newItem(type) : null), [isNew, type])
  const saved = fresh ?? data ?? draft?.base
  const save = useSave(module, type, saved)
  const saving = draft?.saving ?? false
  const gone = isGone(error)

  // The item is another on the server than when the typing began: what was typed goes on
  // from there.
  useEffect(() => {
    if (data && !saving) drafts.rebase(key, data)
  }, [data, saving, drafts, key])
  // What was remembered of it while it is asked for again isn't how it is now.
  useOnOpen(module, type, data && !isFetching && !error ? data : null)
  useEffect(() => {
    if (gone) unpick(picked, `${module}/${type.key}`, [id])
  }, [gone, picked, module, type.key, id])

  // Refused: to the first place that is marked.
  const refusals = draft?.refusals ?? 0
  const known = useRef(refusals)
  useLayoutEffect(() => {
    if (refusals > known.current) focusWrong()
    known.current = refusals
  }, [refusals])

  const base = draft?.base ?? saved
  const change = useCallback<FormChange>(
    (field, next, from) => {
      if (base) drafts.edit(key, type, base, field, next, from)
    },
    [drafts, key, type, base],
  )

  const back = (
    <Link className="back" to={list}>
      ← {type.many}
    </Link>
  )
  if (!saved || (gone && !draft)) {
    if (error) {
      return (
        <Problem
          text={messageOf(error, T.goneItem(type.one))}
          again={gone ? undefined : () => void refetch()}
          link={{ to: list, label: `← ${type.many}` }}
        />
      )
    }
    return (
      <div className="page">
        {back}
        <p className="dim" role="status">
          {T.loading}
        </p>
      </div>
    )
  }

  const values = draft?.values ?? saved
  const heading = isNew ? T.newOne(type.one) : String(saved[type.title_field] || T.untitled)
  const canSave = isNew ? type.can.add : type.can.edit
  const problem = draft?.problem || (error ? messageOf(error, T.goneItem(type.one)) : '')
  const discard = () => {
    // Whether it was saved isn't known: what the server has is asked for again.
    if (draft?.tried) void api.again(itemKey(module, type.key, id))
    drafts.drop([key])
    if (isNew) void navigate(list)
    else focusTitle()
  }
  return (
    <div className="page">
      {back}
      <div className="row head">
        <Title>{heading}</Title>
        {!isNew && (
          <ItemActions
            module={module}
            type={type}
            item={saved}
            saving={saving}
            onGone={() => void navigate(list)}
          />
        )}
      </div>
      {type.note && <p className="dim">{type.note}</p>}
      <div role="alert">
        {problem && (
          <p className="box err">{problem}</p>
        )}
        {draft?.elsewhere && (
          <ChangedElsewhere
            one={type.one}
            onChoose={(tags) => {
              drafts.choose(key, tags)
              focusTitle()
            }}
          />
        )}
      </div>
      {!canSave && draft?.changed && <Stranded draft={draft} onDiscard={discard} />}
      <Form
        module={module}
        type={type}
        id={id}
        values={values}
        heading={heading}
        tried={draft?.tried?.values}
        marks={draft?.marks}
        editable={canSave}
        saving={saving}
        onChange={change}
      />
      {canSave && (isNew || draft) && (
        <SaveBar isNew={isNew} type={type} draft={draft} onSave={() => void save()} onDiscard={discard} />
      )}
    </div>
  )
}
