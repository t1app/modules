import { Link } from 'react-router'
import { useTotal } from '../api.ts'
import { DownloadButton } from '../shell/DownloadButton.tsx'
import { useShell } from '../shell/shell.ts'
import { Title } from '../shell/Title.tsx'
import { T } from '../texts.ts'
import type { ContentType, Module } from '../wire.ts'

export function ModulePage({ module }: { module: Module }) {
  return (
    <div className="page">
      <div className="row head">
        <Title>{module.title}</Title>
        {module.export && <DownloadButton module={module.key} label={T.downloadAll} />}
      </div>
      <p className="dim">{module.description}</p>
      <div className="types">
        {module.types.map((type) => (
          <TypeLine key={type.key} module={module.key} type={type} />
        ))}
      </div>
    </div>
  )
}

function TypeLine({ module, type }: { module: string; type: ContentType }) {
  const { host } = useShell()
  const total = useTotal(module, type.key)
  const address = `${host.base}/${module}/${type.key}`
  return (
    <div>
      <span className="grow">
        <Link className="open" to={address}>
          {type.many}
        </Link>
      </span>
      <span className="dim num">{total.data}</span>
      {type.can.add && (
        <Link className="btn small" to={`${address}/new`}>
          {T.add(type.one)}
        </Link>
      )}
    </div>
  )
}
