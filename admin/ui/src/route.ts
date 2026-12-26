// Where the panel is, from the address below `base` (design §5).
import { NEW } from './draft/values.ts'
import type { ContentType, Description, Module } from './wire.ts'

export type Route =
  | { at: 'start' }
  | { at: 'nowhere' }
  | { at: 'module'; module: Module }
  | { at: 'list'; module: Module; type: ContentType }
  | { at: 'item'; module: Module; type: ContentType; id: string }

export const inside = (base: string, pathname: string) =>
  pathname === base || pathname.startsWith(`${base}/`)

const partsOf = (base: string, pathname: string) =>
  pathname.slice(base.length).split('/').filter(Boolean)

/** The item an address names, whether it exists or not. */
export function itemAt(base: string, pathname: string) {
  const [module = '', type = '', id = ''] = inside(base, pathname) ? partsOf(base, pathname) : []
  return { module, type, id }
}

export function routeOf(base: string, pathname: string, { modules }: Description): Route {
  if (!inside(base, pathname)) return { at: 'nowhere' }
  const [moduleKey, typeKey, id, ...more] = partsOf(base, pathname)
  if (!moduleKey) return { at: 'start' }
  const module = modules.find((each) => each.key === moduleKey)
  if (!module || more.length) return { at: 'nowhere' }
  if (!typeKey) return { at: 'module', module }
  const type = module.types.find((each) => each.key === typeKey)
  if (!type || (id === NEW && !type.can.add)) return { at: 'nowhere' }
  return id ? { at: 'item', module, type, id } : { at: 'list', module, type }
}

/** A module whose only content type has its name: one entry in the menu is enough. */
export const isOneThing = ({ title, types }: Module) =>
  types.length === 1 && types[0]!.many.toLowerCase() === title.toLowerCase()
