# takeone_shop: the shop module

The shop is a take.one module (see `docs/modules/standard.md`): a product catalogue with
variants, stock, photos and categories, products copied from other shops, exports,
and the product, category and index pages of the website. It is off
by default; the owner turns it on in the dashboard (Settings → Modules).

**Stage:** development stage 1 (docs/modules/standard.md §6): main happy paths and the guard
rail are tested.

**Prices aren't set yet:** the module's catalogue entry has no price (`price` is none)
until pricing is decided.

## The key API

The owner's own programs reach the shop with an API key, on the platform host:

```
https://take.one/api/v1/websites/<name>/content/shop/…
```

`<name>` is the website's name (its address `<name>.take.one`). The same key reaches the
website's other modules (for example `…/websites/<name>/content/cms/pages`).

**Keys.** The owner makes them in the dashboard: Settings → API keys. A key is
shown once, when it is made: `tk_<prefix>_<secret>`. A **read** key can view and export;
a **read-write** key can also create, change, publish and change stock. No key
can change a module's settings, turn modules on or off, or manage keys. Revoking a key
stops it at once.

**Rules for every call:**

- Send the key as `Authorization: Bearer <key>`. No cookie, session or CSRF token
  is used; answers are `Cache-Control: no-store` and set no cookie; there are no CORS
  headers (scripts on other websites can't read the answers).
- Limits: 300 requests a minute per key, 600 a minute per client IP. Over the limit
  the answer is 429.
- Errors are JSON, `{"error": {"code": "…", "message": "…"}}`: 401 `invalid_key` (the
  same answer for every key problem), 403 `forbidden` (the key lacks the capability),
  404 `not_found` (also while the shop is off), 400 `invalid` / `refused`, 409 for a
  clash, 413 `too_large`, 429 `rate_limited`.
- Prices are texts in the shop's currency (`"12.50"`), read and written alike.
- While take.one is behind its pre-launch gate, `/api/v1/` is behind it too.

Set these once for the examples below:

```sh
KEY='tk_abcd1234_…'   # the key the dashboard showed
API=https://take.one/api/v1/websites/my-shop/content
```

Products, orders and categories are content types (`takeone_shop/content/`), at the addresses
every module's have (`docs/modules/standard.md` §4). `GET $API` describes them: their fields,
filters and actions. A list takes `q`, `page`, `per_page` and its filters. A change may carry an
`Idempotency-Key`: sent again with the same one, it is done once.

### Products

```sh
curl -H "Authorization: Bearer $KEY" "$API/shop/products?status=live&q=mug"   # also low_stock=true
curl -H "Authorization: Bearer $KEY" "$API/shop/products/42"
```

Create one (a draft unless `"status": "live"`). Its rows (`variants`) are the versions a buyer
chooses between; a new one has an id that starts with `new-`:

```sh
curl -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"name": "Blue mug", "option_names": ["Size"],
       "variants": [{"id": "new-1", "options": ["Small"], "price": "12.50", "stock": 4},
                    {"id": "new-2", "options": ["Large"], "price": "15.00"}]}' \
  "$API/shop/products"
```

Change it: only what is sent changes, and of the rows and photos only those named. A plain
`stock` is the new count; `{"from": 7, "to": 9}` adds the difference to what is there now.
When rows are sent with `options`, `"columns": ["Size"]` beside `set` says which names they are
written for; new `option_names` need the options of every row.

```sh
curl -X PATCH -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"seo_title": "Blue mug, hand made",
       "variants": {"set": [{"id": "91", "price": "13.00", "stock": 12}], "remove": ["92"]}}' \
  "$API/shop/products/42"
```

A photo is sent first, then named by its key (`photos`: `{media, alt, for}`, `for` a row's id):

```sh
curl -X POST -H "Authorization: Bearer $KEY" -F "file=@mug.jpg" "$API/shop/products/photos"
curl -X PATCH -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"photos": {"set": [{"media": "m/…", "alt": "A blue mug"}]}}' "$API/shop/products/42"
```

Up to 100 at once: `do/publish`, `do/unpublish`, `do/archive` and `delete`. One whose stock has a
history is archived in place of deleted; `notice` says so.

```sh
curl -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"ids": ["42", "43"]}' "$API/shop/products/do/publish"
```

### Orders and categories

```sh
# An order's id is its number; `q` looks in the number, the buyer's name and their email.
curl -H "Authorization: Bearer $KEY" "$API/shop/orders?status=to_send"
curl -H "Authorization: Bearer $KEY" "$API/shop/orders/1001"
# Mark up to 100 as sent; `do/paid` (on delivery) and `do/cancel` take one.
curl -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"ids": ["1001", "1002"]}' "$API/shop/orders/do/sent"

curl -H "Authorization: Bearer $KEY" "$API/shop/categories"
curl -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"name": "Mugs"}' "$API/shop/categories"
```

### Exports

```sh
curl -H "Authorization: Bearer $KEY" -o products.csv "$API/shop/products/export"
curl -H "Authorization: Bearer $KEY" -o shop.zip "$API/shop/export"   # with the stock history
```

A big export answers `202` with `{"id": …, "status": "preparing"}`. Ask
`GET $API/shop/export/<id>` until its status is `ready`, then get the address in `download`
(it expires).

## The other doors

- **The panel:** the same paths under `/app/api/sites/<name>/content/…` (session and CSRF).
- **Public (the website):** `/_tk/api/shop/products`, `/_tk/api/shop/products/<slug>`
  and `/_tk/api/shop/categories` on `<name>.take.one`: live products only, cached at
  the edge for 60 s (`Cache-Tag: site-<id>,shop-<id>`, purged on change).
- **The AI:** the assistant's shop tools, with the chatting person's capabilities.
