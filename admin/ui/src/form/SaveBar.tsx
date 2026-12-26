import type { Draft } from '../draft/drafts.ts'
import { isUploading } from '../draft/values.ts'
import { T } from '../texts.ts'
import type { ContentType } from '../wire.ts'

interface Props {
  isNew: boolean
  type: ContentType
  draft: Draft | undefined
  onSave: () => void
  onDiscard: () => void
}

export function SaveBar({ isNew, type, draft, onSave, onDiscard }: Props) {
  const uploading = draft ? isUploading(type, draft.values) : false
  const saving = draft?.saving ?? false
  const torn = Boolean(draft?.elsewhere)
  const state = uploading ? T.uploading : torn ? T.chooseFirst : isNew ? T.unsavedNew : T.unsaved
  return (
    <div className="row savebar">
      <span role="status">{state}</span>
      {/* While saving they are not `disabled`, so that they keep the focus. */}
      <button
        type="button"
        className="btn"
        aria-disabled={saving}
        onClick={() => {
          if (!saving) onDiscard()
        }}
      >
        {T.discard}
      </button>
      <button
        type="button"
        className="btn main"
        disabled={uploading || torn}
        aria-disabled={saving}
        onClick={onSave}
      >
        {saving ? T.saving : T.save}
      </button>
    </div>
  )
}
