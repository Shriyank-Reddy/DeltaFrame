import { initializeApp } from 'firebase/app'
import { browserSessionPersistence, initializeAuth, browserPopupRedirectResolver } from 'firebase/auth'

let account: Promise<ReturnType<typeof initializeAuth>> | undefined

export function getAccount() {
  account ??= createAccount().catch((error: unknown) => {
    account = undefined
    throw error
  })
  return account
}

async function createAccount() {
  const projectId = 'deltaframe-demo'
  const hosts = [projectId + '.web.app', projectId + '.firebaseapp.com']
  if (!hosts.includes(location.hostname)) throw new Error('Sign-in requires the DeltaFrame Firebase site.')
  const response = await fetch('/__/firebase/init.json', {
    credentials: 'omit',
    redirect: 'error',
    signal: AbortSignal.timeout(8000),
  })
  if (!response.ok) throw new Error('Sign-in configuration is unavailable.')
  const config = await response.json()
  if (config.projectId !== projectId || typeof config.apiKey !== 'string' || !config.apiKey) {
    throw new Error('Sign-in configuration is unavailable.')
  }
  const app = initializeApp({ projectId, apiKey: config.apiKey, authDomain: location.hostname }, 'deltaframe-account')
  return initializeAuth(app, { persistence: browserSessionPersistence, popupRedirectResolver: browserPopupRedirectResolver })
}
