// The names of related items: they come from the related content type's own list.
import { useMemo } from 'react'
import { useAll } from './api.ts'
import { useShell } from './shell/shell.ts'
import { T } from './texts.ts'

export interface Named {
  id: string
  name: string
}

export function useNames(module: string, to: string | undefined) {
  const { description } = useShell()
  const type = description.modules
    .find((each) => each.key === module)
    ?.types.find((each) => each.key === to)
  const all = useAll(module, to ?? '', type !== undefined)
  const { data, isError } = all
  const title = type?.title_field ?? ''
  return useMemo(() => {
    const list: Named[] = (type && data ? data : []).map((item) => ({
      id: item.id,
      name: String(item[title] || T.untitled),
    }))
    const names = new Map(list.map((each) => [each.id, each.name]))
    // Until the list is here there is nothing to say; a name it doesn't have is the id.
    const nameOf = (id: string) => names.get(id) ?? (data || isError || !type ? id : '')
    // The type itself, once it is known that it has no items.
    const none = type && data && !data.length ? type : null
    return { list, nameOf, none }
  }, [data, isError, title, type])
}
