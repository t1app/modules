import { T } from '../texts.ts'

interface Props {
  total: number
  narrowed: boolean
  page: number
  pages: number
  onPage: (page: number) => void
}

/** How many there are, and the way to the other pages. */
export function Pager({ total, narrowed, page, pages, onPage }: Props) {
  return (
    <div className="row">
      <p className="help num grow" role="status">
        {narrowed ? T.found(total) : T.total(total)}
      </p>
      {pages > 1 && (
        <nav className="pager row" aria-label={T.pages}>
          <button
            type="button"
            className="btn small"
            disabled={page <= 1}
            onClick={() => onPage(page - 1)}
          >
            {T.previous}
          </button>
          <span className="help num">{T.page(page, pages)}</span>
          <button
            type="button"
            className="btn small"
            disabled={page >= pages}
            onClick={() => onPage(page + 1)}
          >
            {T.next}
          </button>
        </nav>
      )}
    </div>
  )
}
