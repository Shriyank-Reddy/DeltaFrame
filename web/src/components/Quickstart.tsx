import { useEffect, useRef, useState } from 'react'

const STEPS = {
  windows: {
    label: 'Windows (PowerShell)',
    install: [
      'python -m venv .venv',
      '.venv\\Scripts\\python -m pip install C:\\path\\to\\DeltaFrame',
      '.venv\\Scripts\\Activate.ps1',
    ],
  },
  posix: {
    label: 'macOS / Linux',
    install: ['python3 -m venv .venv', '.venv/bin/python -m pip install /path/to/DeltaFrame', 'source .venv/bin/activate'],
  },
} as const

export function Quickstart({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [os, setOs] = useState<keyof typeof STEPS>(() =>
    typeof navigator !== 'undefined' && /Win/i.test(navigator.userAgent) ? 'windows' : 'posix',
  )
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  const s = STEPS[os]
  return (
    <dialog ref={ref} className="dialog" onClose={onClose} aria-labelledby="qs-title">
      <div className="dialog-head">
        <h2 id="qs-title">Record how your Python code runs</h2>
        <button type="button" onClick={onClose} aria-label="Close">
          ✕
        </button>
      </div>
      <p>Run your Before and After versions on your computer, then open their comparison here.</p>
      <p className="warn-text">
        Recording runs your script in a normal Python process with your permissions. It is not a sandbox: only record
        code you trust.
      </p>
      <div className="seg" role="tablist" aria-label="Operating system">
        {(Object.keys(STEPS) as (keyof typeof STEPS)[]).map((k) => (
          <button key={k} type="button" role="tab" aria-selected={os === k} onClick={() => setOs(k)}>
            {STEPS[k].label}
          </button>
        ))}
      </div>
      <ol className="steps">
        <li>
          <h3>Install from a checkout of the DeltaFrame repository</h3>
          <p className="muted small">
            DeltaFrame needs Python 3.12 or newer and a copy of its repository. It is not on PyPI: the package named
            “deltaframe” there is an unrelated project.
          </p>
          <pre className="command">{s.install.join('\n')}</pre>
        </li>
        <li>
          <h3>Record Before, then After</h3>
          <pre className="command">
            {[
              'deltaframe record --root . --script main.py --out baseline.json --label baseline',
              '# ...make your change...',
              'deltaframe record --root . --script main.py --out modified.json --label modified',
            ].join('\n')}
          </pre>
        </li>
        <li>
          <h3>Compare</h3>
          <pre className="command">
            deltaframe compare baseline.json modified.json --out comparison.json --markdown report.md --fail-on high
          </pre>
          <p className="muted small">Exit code 4 means a conclusive regression at or above the --fail-on severity.</p>
        </li>
        <li>
          <h3>Or compare two Git revisions directly</h3>
          <pre className="command">
            deltaframe compare-revisions HEAD~1 HEAD --script main.py --out out/comparison.json --save-traces out/traces
          </pre>
          <p className="muted small">
            Each revision is checked out into a temporary worktree and run in a fresh interpreter. Your checkout is not
            changed.
          </p>
        </li>
        <li>
          <h3>Open the result here</h3>
          <p>
            Choose <strong>Drop or open DeltaFrame recordings</strong> on the home page, or <strong>Import</strong> in a comparison, and select <code>comparison.json</code> together with both trace files, in
            any order. Files are read in this browser tab only: nothing is uploaded or stored.
          </p>
        </li>
      </ol>
    </dialog>
  )
}
