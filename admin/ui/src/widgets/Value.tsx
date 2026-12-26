import type { ReactNode } from 'react'
import { isEmpty } from '../draft/values.ts'
import { day, dayAndTime, httpsAddress, money, size } from '../format.ts'
import { filePath } from '../shell/downloads.ts'
import { useShell } from '../shell/shell.ts'
import { useStore } from '../store.ts'
import { useForm } from '../form/scope.ts'
import { useNames } from '../names.ts'
import { T } from '../texts.ts'
import type { Field, FileOfItem, Pair, Photo, Row } from '../wire.ts'
import { photosClass } from './PhotosWidget.tsx'
import { Pill } from './Pill.tsx'
import { rowsClass } from './RowsWidget.tsx'

interface Props {
  field: Field
  value: unknown
  /** For rows: the names of their first columns. */
  tags?: string[]
}

/** A value that can't be changed here. */
export function Value({ field, value, tags = [] }: Props) {
  const { currency } = useForm()
  if (field.kind !== 'bool' && isEmpty(value)) return <span className="dim">{T.empty}</span>
  if (field.kind === 'rows') return <RowsValue field={field} rows={value as Row[]} tags={tags} />
  if (field.kind === 'photos') return <PhotosValue field={field} photos={value as Photo[]} />
  if (field.kind === 'pairs') return <PairsValue pairs={value as Pair[]} />
  if (field.kind === 'files') return <FilesValue files={value as FileOfItem[]} />
  let shown: ReactNode
  switch (field.kind) {
    case 'choice':
      shown = <Pill choices={field.choices} value={value} />
      break
    case 'money':
      shown = money(value, currency)
      break
    case 'bool':
      shown = value ? T.yes : T.no
      break
    case 'date':
      shown = day(value)
      break
    case 'datetime':
      shown = dayAndTime(value)
      break
    case 'tags':
      shown = (value as string[]).join(', ')
      break
    case 'related':
      shown = <Names to={field.to} ids={[value].flat() as string[]} />
      break
    case 'link': {
      const address = httpsAddress(value)
      shown = address ? (
        <a href={address} target="_blank" rel="noopener noreferrer">
          {field.label} <span aria-hidden="true">↗</span>
        </a>
      ) : (
        `${field.label}: ${String(value)}`
      )
      break
    }
    default:
      shown = String(value)
  }
  return <div className="value">{shown}</div>
}

function Names({ to, ids }: { to: string | undefined; ids: string[] }) {
  const { nameOf } = useNames(useForm().module, to)
  return ids.map(nameOf).join(', ')
}

/** What somebody filled in: each text under its own name. */
function PairsValue({ pairs }: { pairs: Pair[] }) {
  return (
    <dl className="pairs">
      {pairs.map(({ label, text }, at) => (
        <div key={at}>
          <dt>{label}</dt>
          <dd>{text}</dd>
        </div>
      ))}
    </dl>
  )
}

/** Files to save. None is shown here: a stranger may have sent it. */
function FilesValue({ files }: { files: FileOfItem[] }) {
  return (
    <ul className="files">
      {files.map((file) => (
        <FileLine key={file.id} file={file} />
      ))}
    </ul>
  )
}

function FileLine({ file }: { file: FileOfItem }) {
  const { module, type, id } = useForm()
  const { downloads } = useShell()
  const path = filePath(module, type, id, file.id)
  const busy = useStore(downloads, (paths) => paths.has(path))
  return (
    <li>
      <span className="name">{file.name}</span>
      <span className="dim">{size(file.size)}</span>
      <button
        type="button"
        className="btn small"
        aria-label={T.downloadOne(file.name)}
        aria-disabled={busy}
        onClick={() => void downloads.file(path, file.name)}
      >
        {T.download}
      </button>
    </li>
  )
}

function PhotosValue({ field, photos }: { field: Field; photos: Photo[] }) {
  return (
    <div className={photosClass(field)}>
      {photos.map((photo) => (
        <figure className="photo" key={photo.media}>
          <img src={photo.url} alt={photo.alt} />
          {photo.alt && <figcaption className="help">{photo.alt}</figcaption>}
        </figure>
      ))}
    </div>
  )
}

function RowsValue({ field, rows, tags }: { field: Field; rows: Row[]; tags: string[] }) {
  const cells = field.fields ?? []
  const columns = tags.length + cells.length
  const right = ({ kind }: Field) => (kind === 'number' || kind === 'money' ? 'r' : undefined)
  return (
    <div className={columns > 5 ? `${rowsClass(columns)} ro` : 'rows ro'}>
      <table>
        <thead>
          <tr>
            {tags.map((tag) => (
              <th key={tag}>{tag}</th>
            ))}
            {cells.map((cell) => (
              <th key={cell.key} className={right(cell)}>
                {cell.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              {tags.map((tag, at) => (
                <td key={tag} data-label={tag}>
                  {row.options?.[at]}
                </td>
              ))}
              {cells.map((cell) => (
                <td key={cell.key} data-label={cell.label} className={right(cell)}>
                  {isEmpty(row[cell.key]) ? null : <Value field={cell} value={row[cell.key]} />}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
