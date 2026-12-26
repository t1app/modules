import { useEffect, useRef, useState } from 'react'
import { useAfterDraw } from '../afterDraw.ts'
import { pathOf } from '../api.ts'
import type { FieldMarks } from '../draft/marks.ts'
import { useForm } from '../form/scope.ts'
import { useShell } from '../shell/shell.ts'
import { moveFocus } from '../focus.ts'
import { T } from '../texts.ts'
import type { Field, Photo, Row } from '../wire.ts'
import { PhotoCard } from './PhotoCard.tsx'
import type { Change } from './props.ts'
import { uploadPhotos } from './upload.ts'

interface Props {
  id: string
  field: Field
  photos: Photo[]
  /** The rows a photo may belong to, and their field. */
  rows?: Row[]
  rowsField?: Field | null
  marks: FieldMarks['within'] | undefined
  change: Change
}

/** A field for one photo shows it large and whole. */
export const photosClass = (field: Field) => (field.max_items === 1 ? 'photos one' : 'photos')

/** Photos in their order, each with what it shows. */
export function PhotosWidget({ id, field, photos, rows, rowsField, marks, change }: Props) {
  const { api, say } = useShell()
  const { module, type } = useForm()
  const [problems, setProblems] = useState<string[]>([])
  const grid = useRef<HTMLDivElement>(null)
  const shown = useRef(false)
  useEffect(() => {
    shown.current = true
    return () => {
      shown.current = false
    }
  }, [])

  const most = field.max_items ?? Infinity
  // The only one there can be is changed for another, not taken away first.
  const isSwap = most === 1 && photos.length === 1
  const update = (next: (now: Photo[]) => Photo[]) => change((now) => next(now as Photo[]))

  async function add(files: File[]) {
    setProblems([])
    const room = isSwap ? 1 : Math.max(0, most - photos.length)
    const wrong = await uploadPhotos(files.slice(0, room), update, (file) =>
      api.upload(pathOf(module, type, '/photos'), file),
    )
    if (isSwap && !wrong.length) update((now) => now.slice(-1))
    if (files.length > room) wrong.push(T.photoRoom(most, files.length - room))
    if (!wrong.length) return
    if (shown.current) setProblems(wrong)
    else say({ text: wrong.join(' '), bad: true })
  }

  /** The focus goes to a photo's button again: the same one, or its neighbour. */
  const after = useAfterDraw()
  const focusPhoto = (index: number, button: string) =>
    after(() => {
      const card = grid.current?.children[index]
      const wanted =
        card?.querySelector<HTMLElement>(`[data-do="${button}"]:not(:disabled)`) ??
        card?.querySelector<HTMLElement>('button:not(:disabled)') ??
        document.getElementById(id)
      moveFocus(wanted)
    })
  const move = (index: number, by: -1 | 1) => {
    focusPhoto(index + by, by < 0 ? 'earlier' : 'later')
    update((now) => {
      const next = [...now]
      const [photo] = next.splice(index, 1)
      next.splice(index + by, 0, photo!)
      return next
    })
    say({ text: T.photoMoved(index + by + 1) })
  }
  const remove = (index: number) => {
    focusPhoto(Math.min(index, photos.length - 2), 'remove')
    update((now) => now.filter((_, each) => each !== index))
    say({ text: T.photoRemoved })
  }

  return (
    <>
      <div className={photosClass(field)} ref={grid}>
        {photos.map((photo, index) => (
          <PhotoCard
            key={photo.media}
            photo={photo}
            number={index + 1}
            count={photos.length}
            captions={field.captions !== false}
            removable={photos.length > (field.min_items ?? 0)}
            rows={rows}
            rowsField={rowsField}
            marks={marks?.[photo.media]}
            onChange={(what) =>
              update((now) => now.map((each, at) => (at === index ? { ...each, ...what } : each)))
            }
            onMove={(by) => move(index, by)}
            onRemove={() => remove(index)}
          />
        ))}
        {(photos.length < most || isSwap) && (
          <label className="drop">
            <input
              type="file"
              id={id}
              accept="image/*"
              multiple={most > 1}
              onChange={(event) => {
                const files = [...(event.target.files ?? [])]
                event.target.value = '' // the same file again is a change, too
                if (files.length) void add(files)
              }}
            />
            {isSwap ? T.otherPhoto : most === 1 ? T.addPhoto : T.addPhotos}
          </label>
        )}
      </div>
      <div role="alert">
        {problems.map((problem) => (
          <p key={problem} className="err">
            {problem}
          </p>
        ))}
      </div>
    </>
  )
}
