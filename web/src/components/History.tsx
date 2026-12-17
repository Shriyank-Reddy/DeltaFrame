import { useEffect, useRef, useState } from 'react'

export interface HistoryItem {
  key: string
  title: string
  kind: 'demo' | 'import'
  bytes: number
}

interface Props {
  items: HistoryItem[]
  activeKey: string | null
  budget: number
  onOpen: (key: string) => void
  onRemove: (key: string) => void
  onClear: () => void
}

/** In-memory session history. Nothing is persisted; closing the tab forgets everything. */
export function History({ items, activeKey, budget, onOpen, onRemove, onClear }: Props) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])
  const used = items.reduce((n, i) => n + i.bytes, 0)
  const imports = items.filter((i) => i.kind === 'import').length
  return (
    <div className="menu" ref={ref}>
      <button type="button" aria-expanded={open} aria-haspopup="true" onClick={() => setOpen(!open)}>
        History ({items.length})
      </button>
      {open && (
        <div className="menu-pop" role="region" aria-label="Session history">
          <p className="muted small">
            Kept in this tab's memory only ({(used / 1024 / 1024).toFixed(1)} of {budget / 1024 / 1024} MiB). Nothing is
            saved.
          </p>
          <ul className="plain">
            {items.map((i) => (
              <li key={i.key} className={i.key === activeKey ? 'row-hl' : ''}>
                <button
                  type="button"
                  className="link"
                  onClick={() => {
                    onOpen(i.key)
                    setOpen(false)
                  }}
                  aria-current={i.key === activeKey}
                >
                  {i.title}
                </button>
                <span className="muted small"> {i.kind === 'demo' ? 'demo' : `${(i.bytes / 1024).toFixed(0)} KiB`}</span>
                {i.kind === 'import' && (
                  <button type="button" className="icon" aria-label={`Remove ${i.title}`} onClick={() => onRemove(i.key)}>
                    ✕
                  </button>
                )}
              </li>
            ))}
          </ul>
          <button type="button" onClick={onClear} disabled={imports === 0}>
            Clear imported files
          </button>
        </div>
      )}
    </div>
  )
}
