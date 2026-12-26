// Photos on their way to the server. Each stands in the form at once, from the file itself,
// and gets its real address when the server has it.
import { messageOf } from '../api.ts'
import { asPanelError } from '../host.ts'
import { T } from '../texts.ts'
import type { Photo } from '../wire.ts'

let count = 0

const preview = (file: File) =>
  typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : ''

const why = (error: unknown) =>
  asPanelError(error).status === 413
    ? asPanelError(error).message || T.photoTooBig
    : messageOf(error)

/** Uploads one after another, and answers what went wrong, by file. */
export async function uploadPhotos(
  files: File[],
  update: (next: (now: Photo[]) => Photo[]) => void,
  upload: (file: File) => Promise<Pick<Photo, 'media' | 'url'>>,
): Promise<string[]> {
  const waiting = files.map((file) => ({
    file,
    photo: { media: `uploading-${++count}`, url: preview(file), alt: '', for: null, uploading: true },
  }))
  update((now) => [...now, ...waiting.map(({ photo }) => photo)])
  const wrong: string[] = []
  for (const { file, photo } of waiting) {
    try {
      const { media, url } = await upload(file)
      let twice = false
      update((now) => {
        twice = now.some((each) => each.media === media)
        if (twice) return now.filter((each) => each.media !== photo.media)
        return now.map((each) =>
          each.media === photo.media ? { media, url, alt: each.alt, for: each.for } : each,
        )
      })
      if (twice) wrong.push(`${file.name}: ${T.photoTwice}`)
    } catch (error) {
      update((now) => now.filter((each) => each.media !== photo.media))
      wrong.push(`${file.name}: ${why(error)}`)
    }
    if (photo.url) URL.revokeObjectURL(photo.url)
  }
  return wrong
}
