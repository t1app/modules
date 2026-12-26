// Descriptions with only what isn't usual.
import type { Action, Choice, Column, ContentType, Field, Filter, Kind } from '../src/wire.ts'

const EMPTY: Partial<Record<Kind, unknown>> = {
  text: '',
  long: '',
  bool: false,
  tags: [],
  photos: [],
  rows: [],
  pairs: [],
  files: [],
}

export const field = (
  key: string,
  kind: Kind,
  label: string,
  more: Partial<Field> = {},
): Field => ({
  key,
  kind,
  label,
  help: '',
  required: false,
  read_only: false,
  fixed: false,
  aside: false,
  copy: false,
  default: more.many ? [] : (EMPTY[kind] ?? null),
  ...more,
})

export const column = (
  key: string,
  kind: Column['kind'],
  label: string,
  more: Partial<Column> = {},
): Column => ({ key, kind, label, under: '', minor: false, ...more })

export const choice = (value: string, label: string, tone = ''): Choice => ({ value, label, tone })

export const filter = (key: string, label: string, more: Partial<Filter>): Filter => ({
  key,
  label,
  kind: more.to ? 'related' : more.choices ? 'choice' : 'bool',
  choices: [],
  to: '',
  ...more,
})

export const action = (key: string, label: string, more: Partial<Action> = {}): Action => ({
  key,
  label,
  allowed: true,
  when: null,
  confirm: '',
  destructive: false,
  main: false,
  bulk: false,
  inputs: [],
  ...more,
})

export const type = (
  key: string,
  one: string,
  many: string,
  title: string,
  more: Partial<ContentType> & Pick<ContentType, 'fields' | 'columns'>,
): ContentType => ({
  key,
  one,
  many,
  title_field: title,
  note: '',
  empty: '',
  search: true,
  attention: 0,
  export: true,
  currency: '',
  can: { add: false, edit: false, delete: false, move: false },
  filters: [],
  actions: [],
  on_open: '',
  ...more,
})
