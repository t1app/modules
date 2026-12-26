import { T } from '../texts.ts'
import type { Field, Photo, Row } from '../wire.ts'

interface Props {
  photo: Photo
  /** Its place, from 1, among `count`. */
  number: number
  count: number
  /** It has a text of its own. */
  captions: boolean
  removable: boolean
  rows?: Row[]
  rowsField?: Field | null
  marks: Record<string, string> | undefined
  onChange: (what: Partial<Photo>) => void
  onMove: (by: -1 | 1) => void
  onRemove: () => void
}

/** What a row is called where a photo names it. */
export function rowName(row: Row, index: number, field: Field): string {
  const text = field.fields?.find((cell) => cell.kind === 'text')
  return (
    row.options?.filter((each) => each.trim()).join(', ') ||
    (text && String(row[text.key] ?? '').trim()) ||
    T.row(index + 1)
  )
}

export function PhotoCard(props: Props) {
  const { photo, number, count, captions, removable, rows, rowsField, marks } = props
  const { onChange, onMove, onRemove } = props
  const wrong = Object.values(marks ?? {}).join(' ')
  const below = wrong ? `tkp-photo-${number}-wrong` : undefined
  return (
    <div
      className={marks?.[''] ? 'photo wrong' : 'photo'}
      role="group"
      aria-label={T.photo(number)}>
      <img src={photo.url} alt={photo.alt} className={photo.uploading ? 'uploading' : undefined} />
      {photo.uploading ? (
        <span className="help" role="status">
          {T.photoUploading}
        </span>
      ) : (
        <>
          {captions && (
            <input
              type="text"
              value={photo.alt}
              placeholder={T.photoShows}
              aria-label={T.photoShowsName(number)}
              aria-invalid={Boolean(marks?.alt) || undefined}
              aria-describedby={below}
              onChange={(event) => onChange({ alt: event.target.value })}
            />
          )}
          {rowsField && rows && rows.length > 1 && (
            <select
              value={photo.for ?? ''}
              aria-label={T.photoFor(number)}
              aria-invalid={Boolean(marks?.for) || undefined}
              aria-describedby={below}
              onChange={(event) => onChange({ for: event.target.value || null })}
            >
              <option value="">{T.photoForAll}</option>
              {rows.map((row, index) => (
                <option key={row.id} value={row.id}>
                  {rowName(row, index, rowsField)}
                </option>
              ))}
            </select>
          )}
        </>
      )}
      <div className="row">
        <span>
          {count > 1 && (
            <>
              <button
                type="button"
                className="x"
                data-do="earlier"
                aria-label={T.photoEarlier(number)}
                disabled={number === 1}
                onClick={() => onMove(-1)}
              >
                ←
              </button>
              <button
                type="button"
                className="x"
                data-do="later"
                aria-label={T.photoLater(number)}
                disabled={number === count}
                onClick={() => onMove(1)}
              >
                →
              </button>
            </>
          )}
        </span>
        {removable && (
          <button
            type="button"
            className="x"
            data-do="remove"
            aria-label={T.photoRemove(number)}
            onClick={onRemove}
          >
            {T.remove}
          </button>
        )}
      </div>
      {wrong && (
        <span className="err" id={below}>
          {wrong}
        </span>
      )}
    </div>
  )
}
