# The panel (`@takeone/panel`)

Where an owner manages the content of a website: a menu, lists and forms, all drawn from what the server describes (`GET /content`). It is open code (AGPL). It imports nothing from the app and knows no module by name.

## Using it

```tsx
import { Panel, PanelError, type PanelHost } from '@takeone/panel'

<Panel host={host} />
```

- `src/host.ts` says what the host gives. Three things to know:
  - On a 401 `call` throws and stays on the page, so that what was typed isn't lost.
  - A refusal's `fields` must be passed on.
  - `call`'s `headers` must be sent. Whatever changes something carries an `Idempotency-Key`, and the server does a request with the same key once. When an answer is lost, the panel sends the same request again.
- What opening an item does (`on_open`, a message is read then) the panel asks for once, when the item is opened: `src/form/useOnOpen.ts`.
- **It needs a data router around it** (`createBrowserRouter`). Load it lazily: it brings its own styles, all below `.tkp`.
- **It fills a page, or a place in one.** Its layout follows its own width (container queries), never the window's. With `host.close` it lies over something: it fills the element it is in, its bar has only what is needed there, and Escape closes it. With `host.keptUnder` the page keeps it mounted while the address is outside `base`: it is closed then, and keeps what was typed (`src/shell/place.ts`, `Sheet.tsx`). The app does both.
- Without `links.app` it stands for itself: the website's name in the bar, and nothing of take.one.
- `asOf`: another number each time something may have changed that the panel shows; it asks again.
- `known`: what `GET /content` answered to the page around the panel, if it asked. The panel starts with it instead of "Loading…", and asks again.
- `still`: something stood in the panel's place until now, such as a note that its code is loading. The panel then comes without its movement, which would show what is under it once more.
- The page loads the typefaces (Inter, Space Grotesk). The colours and corners are in `src/styles/tokens.css`, which the app imports too.

## Where things are

| Path | What |
|---|---|
| `fixtures/wire.json` | One example of every request and answer. The server's tests write it; the panel's tests answer from it |
| `src/wire.ts`, `src/api.ts` | The answers as types; the requests, and what is remembered |
| `src/draft/` | What was typed: its values, what a change sends, and the places of a refusal |
| `src/shell/`, `src/list/`, `src/form/`, `src/module/` | The frame, the list, one item, a module's page |
| `src/widgets/` | One file for each widget |
| `src/texts.ts` | Every text the panel says by itself |
| `page/` | Its own page, which a website shows at `/admin` (`takeone_admin/views.py`): `npm run build` makes it |
| `dev/` | A page for looking at it, over a pretended server |

## Working on it

- `npm run dev` here, then http://localhost:5180: the mockup's example shop, every widget, and a big shop. The page says how to pretend that something goes wrong.
- `make panel-quick`: types, lint and tests. `make quick` runs it.
