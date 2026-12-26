import { useShell } from '../shell/shell.ts'
import { T } from '../texts.ts'

/** Copies a text, and says so. */
export function useCopy() {
  const { say } = useShell()
  return async (value: string) => {
    try {
      await navigator.clipboard.writeText(value)
      say({ text: T.copied })
    } catch {
      say({ text: T.notCopied, bad: true })
    }
  }
}

/** Copies a value: an email address, a stock number. */
export function CopyButton({ label, value }: { label: string; value: string }) {
  const copy = useCopy()
  return (
    <button
      type="button"
      className="x copy"
      aria-label={T.copyOne(label)}
      title={T.copy}
      onClick={() => void copy(value)}
    >
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
        <rect x="5.5" y="5.5" width="8" height="8" rx="1.5" />
        <path d="M10.5 3.5v-1h-8v8h1" />
      </svg>
    </button>
  )
}
