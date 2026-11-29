// The sign-in page (settings ticket 160; spec "网页登录"): shown in place of a page when the server
// answers 401 (a cloud server without a session; local mode never does). A server with Sign in
// with Slack offers it; one without offers the admin token's form (`POST /auth/token`). Either way
// the page the person was on opens again once they are in: the token's form in place, Slack's
// round trip (which comes back to `/`) through the address kept in `sessionStorage`.

import { useEffect, useState, type FormEvent } from 'react'

import type { AccountSource, SignInMethods } from '../data/source'
import { errorText } from '../format'

/** Where the address to come back to waits while the browser is at Slack. */
export const RETURN_KEY = 'data-agent:return-to'

/** Keeps the address to come back to after Slack's sign-in. */
export function keepReturn(storage: Pick<Storage, 'setItem'>, href: string): void {
  storage.setItem(RETURN_KEY, href)
}

/** The address kept before Slack's sign-in, taken (so it is used once, and a sign-in given up
 *  leaves none behind); null when none, when it is not one of this site's (`base`), or when the
 *  page `landed` on is not the site's root, where Slack's sign-in comes back (any other address is
 *  one the person opened). */
export function takeReturn(storage: Pick<Storage, 'getItem' | 'removeItem'>, base: string, landed: string): string | null {
  const href = storage.getItem(RETURN_KEY)
  if (href === null) return null
  storage.removeItem(RETURN_KEY)
  return landed === base && href.startsWith(base) && !href.startsWith('//') ? href : null
}

export function LoginPage({ account, onSignedIn, here }: { account: AccountSource; onSignedIn: () => void; here: () => string }) {
  const [methods, setMethods] = useState<SignInMethods | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let gone = false
    account
      .methods()
      .then((m) => !gone && setMethods(m))
      .catch((e: unknown) => !gone && setLoadError(errorText(e)))
    return () => {
      gone = true
    }
  }, [account])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await account.signInWithToken(token)
      setToken('')
      onSignedIn()
    } catch (err: unknown) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex-1 flex items-start justify-center p-8" data-testid="login-page">
      <div className="pane p-5 w-[420px] max-w-full flex flex-col gap-3">
        <h1 className="text-[15px] font-semibold">Sign in to data-agent</h1>
        {loadError && (
          <div className="banner banner-fail" role="alert">
            Could not reach the server: {loadError}
          </div>
        )}
        {methods === null && !loadError && <div className="text-ink-3">Loading…</div>}
        {methods?.slack && (
          <a className="btn btn-primary justify-center" href={account.slackSignInUrl} data-testid="slack-sign-in" onClick={() => keepReturn(window.sessionStorage, here())}>
            Sign in with Slack
          </a>
        )}
        {methods && !methods.slack && methods.token && (
          <form className="flex flex-col gap-2" onSubmit={submit} aria-label="Admin token">
            <label className="field">
              Admin token
              <input type="password" autoComplete="current-password" value={token} onChange={(e) => setToken(e.target.value)} required />
            </label>
            <div className="text-[11.5px] text-ink-3">This server has no Sign in with Slack: its organisation admins sign in with the deployment's admin token.</div>
            <button type="submit" className="btn btn-primary justify-center" disabled={busy || !token}>
              {busy ? 'Signing in…' : 'Sign in'}
            </button>
          </form>
        )}
        {methods && !methods.slack && !methods.token && (
          <div className="text-[12px] text-ink-2">
            This server takes no sign-in: every request must carry <code className="mono">Authorization: Bearer &lt;DATA_AGENT_ADMIN_TOKEN&gt;</code>.
          </div>
        )}
        {error && (
          <div className="banner banner-fail" role="alert">
            {error}
          </div>
        )}
      </div>
    </div>
  )
}
