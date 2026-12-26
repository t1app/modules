# Column names and value shapes

Place a column by its header, then by its values. One that neither makes clear is left out
and named in the report.

## Names

You know the usual headers in the owner's language. What is easily mistaken:

- **Name**: "артикул", "Artikel", "article" are the name when their values are words, and the SKU when they are codes.
- **Price**: the selling price. With a sale price beside a normal one ("compare at", "old price", "RRP"), the lower is `price` and the higher `was_price`. A cost or purchase price is never a price.
- **SKU**: code, article number, reference, model, barcode, EAN.
- **Parent product**: handle, parent, group, product id, or a model that rows share.
- **Description**: a short description only when there is no other.
- **Options**: size, colour, material, style, "option1 name" with "option1 value", "attribute 1".

Leave out: cost, supplier, VAT rate, weight, dimensions, status, visibility, dates. Name one in the report only when the owner seems to expect it.

## Shop exports

- **This shop's own export** (`product_slug, name, description, status, categories, tags,
  seo_title, seo_description, option1_name, option1_value, … option3_value, sku, price,
  was_price, track_stock, stock, low_stock, photos`): one row a variant, rows of one
  product share `product_slug`. `categories` holds category names split by `|`, a
  subcategory as `Parent>Child`. `price` and `was_price` are written in the currency's
  units (`12.50`). `track_stock` is `true` or `false`.
- **Shopify** (`Handle, Title, Body (HTML), Vendor, Type, Tags, Option1 Name, Option1
  Value, …, Variant SKU, Variant Price, Variant Compare At Price, Variant Inventory Qty,
  Image Src`): rows of one product share `Handle`; only the first row has the `Title` and
  `Body (HTML)`. `Image Src` is a link: not a photo the owner sent, leave it out.
- **WooCommerce** (`ID, Type, SKU, Name, Short description, Description, Regular price,
  Sale price, Stock, Categories, Images, Parent, Attribute 1 name, Attribute 1 value(s)`):
  a `variable` row is the product, its `variation` rows (with `Parent` its SKU or `id:N`)
  are the variants. `Regular price` with a `Sale price`: the sale price is `price`,
  the regular one `was_price`. `Categories` are split by `,`, a subcategory as
  `Parent > Child`.

## Value shapes

| Cell | Reads as |
|---|---|
| `12.50`, `12,50`, `12.5` (a number) | 12.50 |
| `1 234,56`, `1.234,56`, `1,234.56`, `1'234.56` | 1234.56 |
| `€12,50`, `12,50 €`, `EUR 12.50`, `12.50 лв.`, `12 zł`, `¥1200` | the amount; the sign must be the shop's currency's |
| `12` in a column of prices like `12.90` | 12.00 |
| `1,234`, `1.234` (three digits after the only separator) | read in code, by the column's other prices; the row is skipped when those contradict each other |
| `from 12.50`, `12.50 / kg`, `12–15`, `on request`, `-` | unreadable: the row is skipped |
| `S/M/L`, `S, M, L`, `S \| M \| L`, `S; M; L` | three option values |
| `Red / XL` in one "variant" column | two options, when every row has the same two parts |
| `10`, `10 pcs`, `10 бр.` | stock 10 |
| `in stock`, `yes`, `available` | no count. A column of only such words: `track_stock` false and no `stock`. Among counts, the row is skipped |
| `0` | stock 0 |
| `out of stock`, `no`, `sold out` among counts | stock 0, with the `map` of the `stock` field: `{"out of stock": 0}` (without it the row is skipped) |
| `Kitchen > Mugs`, `Kitchen/Mugs` | the shop's category named `Mugs` |
| `a.jpg, b.jpg`, `a.jpg\|b.jpg` | two photo file names |
| a link (`https://…`) in a photo column | not a photo the owner sent: leave it out, and say so once in the report |
