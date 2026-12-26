// A list's search, filters and page, in the page's address and in the request.
import { PER_PAGE } from '../api.ts'
import type { ContentType } from '../wire.ts'

export interface Query {
  q: string
  filters: Record<string, string>
  page: number
}

export function readQuery(type: ContentType, params: URLSearchParams): Query {
  const filters: Record<string, string> = {}
  for (const { key } of type.filters) {
    const value = params.get(key)
    if (value) filters[key] = value
  }
  const page = Number(params.get('page'))
  return {
    q: type.search ? (params.get('q') ?? '') : '',
    filters,
    page: Number.isSafeInteger(page) && page > 1 ? page : 1,
  }
}

/** For the address: only what differs from the plain list. */
export function writeQuery({ q, filters, page }: Query): URLSearchParams {
  const params = new URLSearchParams()
  if (q) params.set('q', q)
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value)
  if (page > 1) params.set('page', String(page))
  return params
}

export function requestOf(query: Query): string {
  const params = writeQuery({ ...query, q: query.q.trim() })
  params.set('page', String(query.page))
  params.set('per_page', String(PER_PAGE))
  return params.toString()
}

export const isNarrowed = ({ q, filters }: Query) =>
  Boolean(q.trim()) || Object.keys(filters).length > 0
