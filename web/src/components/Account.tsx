import { useEffect, useState } from 'react'
import { GoogleAuthProvider, onAuthStateChanged, signInWithPopup, signOut, type Auth } from 'firebase/auth'
import { getAccount } from '../model/account'
import { clearSaved, readSaved, removeComparison, saveComparison, type ComparisonSummary, type SavedComparison } from '../model/savedHistory'
import { formatCount } from '../model/format'
import type { DemoId } from '../demo'

const exampleNames: Record<DemoId, string> = { orders: 'Orders', pricing: 'Pricing', inventory: 'Inventory' }

export default function Account({ summary, onOpenExample }: {
  summary: ComparisonSummary | null
  onOpenExample: (id: DemoId) => void
}) {
  const [auth, setAuth] = useState<Auth | null>(null)
  const [identity, setIdentity] = useState<string | null>(null)
  const [rows, setRows] = useState<SavedComparison[]>([])
  const [busy, setBusy] = useState(true)
  const [message, setMessage] = useState('')
  const [confirmClear, setConfirmClear] = useState(false)

  useEffect(() => {
    let closed = false
    let unsubscribe: (() => void) | undefined
    void getAccount().then((service) => {
      if (closed) return
      setAuth(service)
      unsubscribe = onAuthStateChanged(service, (user) => {
        setRows([])
        setIdentity(user?.uid ?? null)
        setConfirmClear(false)
        setBusy(false)
        if (!user) return
        try {
          setRows(readSaved(localStorage, user.uid))
        } catch {
          setMessage('This browser is blocking saved history.')
        }
      })
    }).catch(() => {
      if (closed) return
      setBusy(false)
      setMessage('Google sign-in is unavailable here. You can still use DeltaFrame without signing in.')
    })
    return () => {
      closed = true
      unsubscribe?.()
    }
  }, [])

  async function changeAccount() {
    if (!auth) return
    setBusy(true)
    setMessage('')
    try {
      if (identity) await signOut(auth)
      else await signInWithPopup(auth, new GoogleAuthProvider())
    } catch (error) {
      const code = (error as { code?: string }).code ?? ''
      setMessage(
        identity
          ? 'Could not sign out. Try again.'
          : /configuration-not-found|operation-not-allowed|unauthorized-domain/.test(code)
            ? 'Google sign-in is not set up on this site yet. You can still use DeltaFrame without signing in.'
            : 'Google sign-in did not finish. Check whether your browser blocked the pop-up, then try again.',
      )
    } finally {
      setBusy(false)
    }
  }

  function updateHistory(action: (uid: string) => SavedComparison[], success: string) {
    if (!identity || auth?.currentUser?.uid !== identity) return
    try {
      setRows(action(identity))
      setMessage(success)
    } catch {
      setMessage('This browser could not update saved history.')
    }
  }

  return (
    <div className="account-content">
      <h2>Saved history</h2>
      <p>Sign in with Google to save comparison summaries in this browser. Saved history stays on this device.</p>
      <p className="muted small">Only call totals, the date and the bundled example name, if used, are saved. Imported files stay in the open tab. Google and Firebase handle sign-in.</p>
      <div className="account-actions">
        <button type="button" onClick={() => void changeAccount()} disabled={busy || !auth}>
          {busy ? 'Connecting…' : identity ? 'Sign out' : 'Continue with Google'}
        </button>
        {identity && summary && (
          <button type="button" className="primary" onClick={() => updateHistory(
            (uid) => saveComparison(localStorage, uid, summary), 'Comparison summary saved.',
          )}>Save this comparison</button>
        )}
      </div>
      {message && <p role="status">{message}</p>}
      {identity && (
        <>
          {rows.length ? <ul className="account-rows">
            {rows.map((row) => (
              <li key={row.id}>
                <div>
                  <strong>{row.example ? exampleNames[row.example] : 'Imported comparison'}</strong>
                  <span className="muted small">{new Date(row.savedAt).toLocaleString()} · {formatCount(row.beforeCalls)} → {formatCount(row.afterCalls)} calls</span>
                </div>
                <div className="account-actions">
                  {row.example && <button type="button" onClick={() => {
                    if (row.example) onOpenExample(row.example)
                  }}>Open example</button>}
                  <button type="button" onClick={() => updateHistory(
                    (uid) => removeComparison(localStorage, uid, row.id), 'Summary removed.',
                  )}>Remove</button>
                </div>
              </li>
            ))}
          </ul> : <p className="muted">No saved comparisons yet.</p>}
          {rows.length > 0 && (confirmClear ? <div className="account-actions">
            <button type="button" onClick={() => {
              updateHistory((uid) => { clearSaved(localStorage, uid); return [] }, 'Saved history cleared.')
              setConfirmClear(false)
            }}>Delete all saved summaries</button>
            <button type="button" onClick={() => setConfirmClear(false)}>Cancel</button>
          </div> : <button type="button" onClick={() => setConfirmClear(true)}>Clear saved history</button>)}
        </>
      )}
      <a href={import.meta.env.BASE_URL + 'privacy.html'}>Privacy</a>
    </div>
  )
}
