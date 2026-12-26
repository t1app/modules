// fixtures/wire.json as a small website: every widget there is.
import json from '../fixtures/wire.json'
import type { ContentType, Item } from '../src/wire.ts'
import { picture } from './pictures.ts'
import type { PretendModule } from './server.ts'

const [module] = json.description.answer.body.modules
const [notes, labels] = module!.types as unknown as ContentType[]
const item = structuredClone(json.item.answer.body) as unknown as Item & { photos: { url: string }[] }
item.photos[0]!.url = picture(25, 'mug')
item.photos[1]!.url = picture(200, 'mug')

export const wire: PretendModule[] = [
  {
    ...module!,
    types: [
      {
        type: notes!,
        items: [item],
        list: () => ({ photo: picture(25, 'mug'), from_price: '24.00', stock: 10, low: false }),
        sets: { finish: { state: 'done' }, reopen: { state: 'open' } },
        waits: ({ state }) => state === 'open',
      },
      {
        type: labels!,
        items: ['cups', 'gifts', 'kitchen'].map((id) => ({
          id,
          name: id[0]!.toUpperCase() + id.slice(1),
          parent: null,
        })),
        list: () => ({ notes: 1 }),
      },
    ],
  },
]
