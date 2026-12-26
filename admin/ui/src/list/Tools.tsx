import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { useNames } from '../names.ts'
import { T } from '../texts.ts'
import type { ContentType, Filter } from '../wire.ts'
import type { Query } from './query.ts'

const TYPING_MS = 250

interface Props {
  module: string
  type: ContentType
  query: Query
  onChange: (next: Partial<Query>, replace?: boolean) => void
}

/** The search and the filters above a list. */
export function Tools({ module, type, query, onChange }: Props) {
  if (!type.search && !type.filters.length) return null
  const setFilter = (key: string, value: string) =>
    onChange({
      filters: Object.fromEntries(
        Object.entries({ ...query.filters, [key]: value }).filter(([, each]) => each),
      ),
    })
  return (
    <div className="row tools" role="search">
      {type.search && (
        <Search
          name={T.search(type.many)}
          q={query.q}
          onSearch={(q) => onChange({ q }, true)}
        />
      )}
      {type.filters.map((filter) => {
        const props = {
          filter,
          value: query.filters[filter.key] ?? '',
          onChange: (value: string) => setFilter(filter.key, value),
        }
        if (filter.kind === 'bool') return <YesFilter key={filter.key} {...props} />
        if (filter.kind === 'related') {
          return <RelatedFilter key={filter.key} module={module} {...props} />
        }
        return (
          <SelectFilter
            key={filter.key}
            options={filter.choices.map(({ value, label }) => ({ id: value, name: label }))}
            {...props}
          />
        )
      })}
    </div>
  )
}

/** Searches once the typing rests. */
function Search({ name, q, onSearch }: { name: string; q: string; onSearch: (q: string) => void }) {
  const [text, setText] = useState(q)
  const asked = useRef(q)
  const search = useEffectEvent(onSearch)
  useEffect(() => {
    if (q === asked.current) return // our own, or nothing new
    asked.current = q
    setText(q) // Back, or a link
  }, [q])
  useEffect(() => {
    if (text === asked.current) return
    const timer = setTimeout(() => {
      asked.current = text
      search(text)
    }, TYPING_MS)
    return () => clearTimeout(timer)
  }, [text])
  return (
    <input
      type="search"
      placeholder={name}
      aria-label={name}
      value={text}
      onChange={(event) => setText(event.target.value)}
    />
  )
}

interface FilterProps {
  filter: Filter
  value: string
  onChange: (value: string) => void
}

function SelectFilter({
  filter,
  value,
  onChange,
  options,
}: FilterProps & { options: { id: string; name: string }[] }) {
  return (
    <select
      aria-label={filter.label}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">{filter.label}</option>
      {options.map(({ id, name }) => (
        <option key={id} value={id}>
          {name}
        </option>
      ))}
    </select>
  )
}

function RelatedFilter({ module, ...props }: FilterProps & { module: string }) {
  const { list } = useNames(module, props.filter.to)
  return <SelectFilter {...props} options={list} />
}

function YesFilter({ filter, value, onChange }: FilterProps) {
  return (
    <label className="check">
      <input
        type="checkbox"
        checked={value === 'true'}
        onChange={(event) => onChange(event.target.checked ? 'true' : '')}
      />
      {filter.label}
    </label>
  )
}
