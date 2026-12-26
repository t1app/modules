// The values of a form: a new item's, a new row's, and what a change of one field does to the
// others.
import type { ContentType, Field, Item, Photo, Row } from '../wire.ts'

export const NEW = 'new'
const NEW_ROW = 'new-'

export const isNewRow = (row: Row) => row.id.startsWith(NEW_ROW)

/** Whether this member may set the field on this form (or, for a cell, in this row). */
export const canSet = (field: Field, isNew: boolean) => !field.read_only && (isNew || !field.fixed)

export const isUploading = (type: ContentType, values: Item) =>
  type.fields.some(
    ({ key, kind }) => kind === 'photos' && (values[key] as Photo[]).some((each) => each.uploading),
  )

export const isEmpty = (value: unknown) =>
  value === null ||
  value === undefined ||
  (typeof value === 'string' && !value.trim()) ||
  (Array.isArray(value) && !value.length)

/** An id for the next new row: photos name rows by it until the server gives its own. */
function nextRowId(rows: Row[]): string {
  const used = rows.filter(isNewRow).map((row) => Number(row.id.slice(NEW_ROW.length)) || 0)
  return `${NEW_ROW}${Math.max(0, ...used) + 1}`
}

export function newRow(field: Field, rows: Row[], tags: string[]): Row {
  const row: Row = { id: nextRowId(rows) }
  if (field.columns_from) row.options = tags.map(() => '')
  for (const cell of field.fields ?? []) row[cell.key] = cell.default
  return row
}

export function newItem(type: ContentType): Item {
  const item: Item = { id: NEW, currency: type.currency }
  for (const field of type.fields) item[field.key] = field.default
  for (const field of type.fields) {
    if (field.kind !== 'rows' || field.read_only) continue
    const tags = tagsOf(field, item)
    let rows = item[field.key] as Row[]
    while (rows.length < (field.min_items ?? 0)) rows = [...rows, newRow(field, rows, tags)]
    item[field.key] = rows
  }
  return item
}

/** The tags that give a rows field its first columns. */
export const tagsOf = (field: Field, values: Item) =>
  field.columns_from ? (values[field.columns_from] as string[]) : NO_TAGS
const NO_TAGS: string[] = []

/** `values` with a field set, and what hangs on it:
 * - tags: the rows' cells follow their columns. `from` says where each tag was before (-1:
 *   it is new), so a renamed or moved tag keeps its column;
 * - rows: a photo of a row that is gone belongs to none. */
export function withField(
  type: ContentType,
  values: Item,
  key: string,
  value: unknown,
  from?: number[],
): Item {
  if (Object.is(values[key], value)) return values
  const next: Item = { ...values, [key]: value }
  for (const field of type.fields) {
    if (field.kind === 'rows' && field.columns_from === key && from) {
      next[field.key] = (values[field.key] as Row[]).map((row) => ({
        ...row,
        options: from.map((was) => row.options?.[was] ?? ''),
      }))
    }
    if (field.kind === 'photos' && field.for_rows === key) {
      const rows = new Set((value as Row[]).map((row) => row.id))
      const photos = values[field.key] as Photo[]
      if (photos.some((photo) => photo.for !== null && !rows.has(photo.for))) {
        next[field.key] = photos.map((photo) =>
          photo.for === null || rows.has(photo.for) ? photo : { ...photo, for: null },
        )
      }
    }
  }
  return next
}
