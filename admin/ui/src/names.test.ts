// The panel knows no module by name (design §5): what it shows comes from the description.
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from 'vitest'

const src = import.meta.dirname
const modules = readdirSync(join(src, '../../..')).filter(
  (folder) => /^[a-z]/.test(folder) && !['core', 'admin', 'server'].includes(folder),
)

test('no source file names a module', () => {
  expect(modules).toContain('shop')
  const files = readdirSync(src, { recursive: true, encoding: 'utf8' }).filter(
    (file) => /\.(tsx?|css)$/.test(file) && !file.endsWith('names.test.ts'),
  )
  expect(files.length).toBeGreaterThan(40)
  const name = new RegExp(`(^|[^a-z])(${modules.join('|')})s?($|[^a-z])`, 'i')
  const found = files.flatMap((file) =>
    readFileSync(join(src, file), 'utf8')
      .split('\n')
      .flatMap((line, at) => (name.test(line) ? [`${file}:${at + 1}: ${line.trim()}`] : [])),
  )
  expect(found).toEqual([])
})

test('nothing is imported from outside the package', () => {
  const files = readdirSync(src, { recursive: true, encoding: 'utf8' }).filter((file) =>
    /\.tsx?$/.test(file),
  )
  const found = files.flatMap((file) =>
    [...readFileSync(join(src, file), 'utf8').matchAll(/from '([^']+)'/g)]
      .map(([, from]) => from!)
      .filter((from) => /takeone|frontend|platform/.test(from))
      .map((from) => `${file}: ${from}`),
  )
  expect(found).toEqual([])
})
