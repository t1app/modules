// What the server says (fixtures/wire.json shows one of each; the values are explained in
// takeone_core.contracts.content).

export type Kind =
  | 'text'
  | 'long'
  | 'number'
  | 'money'
  | 'choice'
  | 'bool'
  | 'date'
  | 'datetime'
  | 'tags'
  | 'related'
  | 'photos'
  | 'rows'
  | 'link'
  | 'pairs'
  | 'files'

export interface Choice {
  value: string
  label: string
  tone: string
}

export interface Field {
  key: string
  kind: Kind
  label: string
  help: string
  required: boolean
  read_only: boolean
  fixed: boolean
  aside: boolean
  copy: boolean
  default: unknown
  max_length?: number | null
  /** An email address: a button begins an email to it. */
  mailto?: boolean
  min?: number | null
  max?: number | null
  counted?: boolean
  choices?: Choice[]
  to?: string
  many?: boolean
  for_rows?: string
  /** Photos: each has a text of its own. */
  captions?: boolean
  fields?: Field[]
  one?: string
  columns_from?: string
  min_items?: number | null
  max_items?: number | null
}

export interface Column {
  key: string
  label: string
  kind: Kind | 'photo'
  under: string
  minor: boolean
}

export interface Filter {
  key: string
  label: string
  kind: 'choice' | 'related' | 'bool'
  choices: Choice[]
  to: string
}

export interface Action {
  key: string
  label: string
  allowed: boolean
  when: { field: string; values: string[] } | null
  confirm: string
  destructive: boolean
  main: boolean
  bulk: boolean
  /** What the panel asks for before it runs it, in a small form; none for most. */
  inputs: Field[]
}

export interface ContentType {
  key: string
  one: string
  many: string
  title_field: string
  note: string
  empty: string
  search: boolean
  attention: number
  export: boolean
  currency: string
  can: { add: boolean; edit: boolean; delete: boolean; move: boolean }
  fields: Field[]
  columns: Column[]
  filters: Filter[]
  actions: Action[]
  /** The action the panel runs when somebody opens an item (useOnOpen.ts); "" for none. */
  on_open: string
}

export interface Module {
  key: string
  title: string
  description: string
  export: boolean
  types: ContentType[]
}

export interface Description {
  modules: Module[]
}

export interface Item {
  id: string
  currency?: string
  [key: string]: unknown
}

export interface Row {
  id: string
  options?: string[]
  [key: string]: unknown
}

export interface Photo {
  media: string
  url: string
  alt: string
  for: string | null
  /** Only here, while the server doesn't have it yet. */
  uploading?: boolean
}

/** What somebody filled in, under the name it had. */
export interface Pair {
  label: string
  text: string
}

export interface FileOfItem {
  id: string
  name: string
  size: number
}

export interface ListAnswer {
  items: Item[]
  total: number
  page: number
  per_page: number
}

export interface Saved {
  item: Item
  notice: string
}

export interface Done {
  count: number
  notice: string
}

export interface Export {
  id: number
  status: string
  failure: string
  download: string | null
}
