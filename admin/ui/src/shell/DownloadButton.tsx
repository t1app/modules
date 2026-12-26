import { useStore } from '../store.ts'
import { exportPath } from './downloads.ts'
import { useShell } from './shell.ts'

export function DownloadButton({ module, type, label }: { module: string; type?: string; label: string }) {
  const { downloads } = useShell()
  const busy = useStore(downloads, (paths) => paths.has(exportPath(module, type)))
  return (
    <button
      type="button"
      className="btn"
      aria-disabled={busy}
      onClick={() => void downloads.start(module, type)}
    >
      {label}
    </button>
  )
}
