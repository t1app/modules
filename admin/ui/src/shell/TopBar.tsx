import type { PanelHost } from '../host.ts'
import { T } from '../texts.ts'
import { MENU_ID } from './Menu.tsx'

interface Props {
  host: PanelHost
  /** The menu's button, on a narrow panel; none while there is no menu yet. */
  menu?: { isOpen: boolean; toggle: () => void }
}

/** Over another page (`host.close`) the bar has only what is needed there. */
export function TopBar({ host, menu }: Props) {
  return (
    <header className="top">
      {menu && (
        <button
          type="button"
          className="btn small menu-btn"
          aria-expanded={menu.isOpen}
          aria-controls={MENU_ID}
          onClick={menu.toggle}
        >
          {T.menu}
        </button>
      )}
      <b>{host.close || !host.links.app ? T.admin : 'take.one'}</b>
      {!host.close && <span className="site">{host.website.name}</span>}
      <span className="grow" />
      {host.links.isBack ? (
        <a className="btn small view" href={host.links.website}>
          {T.backToWebsite}
        </a>
      ) : (
        <a className="btn small view" href={host.links.website} target="_blank" rel="noopener">
          {T.openWebsite}
        </a>
      )}
      {host.close && (
        <button type="button" className="btn small" onClick={host.close}>
          {T.closePanel}
        </button>
      )}
      {!host.close && host.links.app && (
        <a className="btn small" href={host.links.app}>
          {T.backToApp}
        </a>
      )}
    </header>
  )
}
