import { useMemo, useRef, useState, type ReactNode } from 'react'
import { diffLines } from 'diff'

const MAX_CODE_BYTES = 256 * 1024
const MAX_PREVIEW_LINES = 300

type CodeFile = { name: string; text: string }

export function DropTarget({ onFiles, children }: { onFiles: (files: FileList) => void; children: ReactNode }) {
  const [dragging, setDragging] = useState(false)
  return (
    <div
      className="drop-target"
      data-dragging={dragging}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
        setDragging(true)
      }}
      onDragLeave={(event) => {
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return
        setDragging(false)
      }}
      onDrop={(event) => {
        event.preventDefault()
        setDragging(false)
        if (event.dataTransfer.files.length) onFiles(event.dataTransfer.files)
      }}
    >
      {children}
    </div>
  )
}

function CodePicker({ label, file, onChange }: { label: string; file: CodeFile | null; onChange: (file: CodeFile) => void }) {
  const picker = useRef<HTMLInputElement>(null)
  const request = useRef(0)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  async function open(files: FileList | null) {
    if (!files?.length) return
    const sequence = ++request.current
    setError('')
    setPending(false)
    if (files.length !== 1) {
      setError('Choose one Python file for this version.')
      return
    }
    const [next] = Array.from(files)
    if (!/\.py$/i.test(next.name) || next.size > MAX_CODE_BYTES) {
      setError('Choose a .py file up to 256 KB.')
      return
    }
    setPending(true)
    try {
      const body = await next.arrayBuffer()
      const source = new TextDecoder('utf-8', { fatal: true }).decode(body)
      if (sequence !== request.current) return
      if (source.includes('\0')) throw new Error('Binary file')
      onChange({ name: next.name, text: source })
    } catch {
      if (sequence === request.current) setError('Choose a Python file saved as UTF-8 plain text.')
    } finally {
      if (sequence === request.current) setPending(false)
    }
  }

  return (
    <DropTarget onFiles={(files) => void open(files)}>
      <span className="source-label">{label}</span>
      <button type="button" onClick={() => picker.current?.click()} aria-label={`Choose ${label.toLowerCase()} Python file`}>
        {pending ? 'Reading file…' : file?.name ?? 'Drop a .py file or browse'}
      </button>
      <input
        ref={picker}
        hidden
        type="file"
        accept=".py"
        aria-label={`${label} Python file`}
        onChange={(event) => {
          void open(event.target.files)
          event.target.value = ''
        }}
      />
      {error && <p className="source-error" role="alert">{error}</p>}
    </DropTarget>
  )
}

function CodeChanges({ before, after }: { before: CodeFile; after: CodeFile }) {
  const changes = useMemo(() => diffLines(before.text, after.text, {
    stripTrailingCr: true, maxEditLength: 4000, timeout: 150,
  }), [before.text, after.text])
  if (!changes) return <p role="status">These files differ too much for a quick preview. Try a smaller pair of files.</p>

  const edited = changes.filter((change) => change.added || change.removed)
  const added = edited.reduce((sum, change) => sum + (change.added ? change.count : 0), 0)
  const removed = edited.reduce((sum, change) => sum + (change.removed ? change.count : 0), 0)
  if (edited.length === 0) return <p className="code-result" role="status">The two versions have the same code.</p>

  let remaining = MAX_PREVIEW_LINES
  const preview = edited.flatMap((change) => {
    if (remaining <= 0) return []
    const lines = change.value.replace(/\n$/, '').split('\n').slice(0, remaining)
    remaining -= lines.length
    return lines.map((line) => ({ line, added: Boolean(change.added) }))
  })
  return (
    <section className="code-result" aria-labelledby="code-result-title">
      <h3 id="code-result-title">What changed?</h3>
      <p role="status">
        The After file adds {added} {added === 1 ? 'line' : 'lines'} and removes {removed} {removed === 1 ? 'line' : 'lines'}.
        {' '}A changed line appears as one removal and one addition.
      </p>
      <pre aria-label="Changed lines"><code>
        {preview.map(({ line, added }, index) => (
          <span key={index} className={added ? 'code-added' : 'code-removed'}>{added ? '+ ' : '− '}{line}{'\n'}</span>
        ))}
      </code></pre>
      {added + removed > MAX_PREVIEW_LINES && <p className="muted small">Showing the first {MAX_PREVIEW_LINES} changed lines.</p>}
    </section>
  )
}

export function Welcome({ onExample, onImport, onBrowse, onQuickstart }: {
  onExample: () => void
  onImport: (files: FileList) => void
  onBrowse: () => void
  onQuickstart: () => void
}) {
  const [before, setBefore] = useState<CodeFile | null>(null)
  const [after, setAfter] = useState<CodeFile | null>(null)
  return (
    <div className="welcome">
      <section className="welcome-intro" aria-labelledby="welcome-title">
        <h2 id="welcome-title">See what changed between two versions of your Python code.</h2>
        <button type="button" className="primary" onClick={onExample}>Try an example</button>
      </section>
      <section className="welcome-panel" aria-labelledby="compare-code-title">
        <h3 id="compare-code-title">Compare your code</h3>
        <p className="muted">Drop your original Python file into Before and your updated file into After.</p>
        <div className="source-pair">
          <CodePicker label="Before" file={before} onChange={setBefore} />
          <CodePicker label="After" file={after} onChange={setAfter} />
        </div>
        {before && after && <CodeChanges before={before} after={after} />}
      </section>
      <section className="welcome-panel" aria-labelledby="open-runs-title">
        <h3 id="open-runs-title">Compare what happened when it ran</h3>
        <p className="muted">Record both versions on your computer to see changes in function calls and errors.</p>
        <DropTarget onFiles={onImport}>
          <button type="button" onClick={onBrowse}>Drop or open DeltaFrame recordings</button>
        </DropTarget>
        <button type="button" className="link" onClick={onQuickstart}>How to record my code</button>
      </section>
    </div>
  )
}
