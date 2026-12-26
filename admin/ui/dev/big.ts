// The shop with 5,000 products, the first of which has 100 rows: for trying how quick it is.
import type { Row } from '../src/wire.ts'
import type { PretendModule } from './server.ts'
import { shop } from './shop.ts'

const [first, ...others] = shop
const [products, ...types] = first!.types
const mug = products!.items[0]!

export const big: PretendModule[] = [
  {
    ...first!,
    types: [
      {
        ...products!,
        items: Array.from({ length: 5000 }, (_, index) => ({
          ...mug,
          id: `product-${index + 1}`,
          name: `Product ${index + 1}`,
          rows: Array.from({ length: index ? 1 : 100 }, (__, at) => ({
            ...(mug.rows as Row[])[0]!,
            id: `r${at + 1}`,
            options: [`Glaze ${at + 1}`],
            sku: `SKU-${index + 1}-${at + 1}`,
          })),
        })),
      },
      ...types,
    ],
  },
  ...others,
]
