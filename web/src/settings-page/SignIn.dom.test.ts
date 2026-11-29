// @vitest-environment jsdom
//
// Signing in (settings ticket 160; spec "网页登录"): the app built for `data-agent web`, against a
// stand-in server. An `/api` answer of 401 puts the sign-in page in the page's place; a server with
// Sign in with Slack offers its button (keeping the address to come back to), one without the admin
// token's form; a token that is let in opens the page the person was on again, a wrong one says so.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { RETURN_KEY } from './LoginPage'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const SALES = 'channel:slack:T0ACME001:C0SALES01'
const LAYER = {
  scope: SALES,
  keys: [{ key: 'instructions.text', value: 'Answer in euros.', source: 'channel', locked: false, editable: true, resettable: true, kind: 'behavior', type: 'str', choices: [] }],
  sources: [],
  mismatches: [],
  errors: [],
}

type Server = { slack: boolean; token: boolean; signedIn: boolean; calls: string[] }

function stand(server: Server) {
  const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  return vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    server.calls.push(`${method} ${url}`)
    if (url === '/auth/methods') return json(200, { slack: server.slack, token: server.token })
    if (url === '/auth/token') {
      const { token } = JSON.parse(String(init?.body)) as { token: string }
      if (token !== 'right-token') return json(401, { detail: 'wrong token' })
      server.signedIn = true
      return json(200, { user: null, workspace: null, org_admin: true })
    }
    if (!server.signedIn) return json(401, { detail: 'sign in (a session cookie) or send Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN>' })
    if (url === '/api/me') return json(200, { user: null, workspace: null, org_admin: true })
    if (url.startsWith('/api/settings/history')) return json(200, [])
    if (url.startsWith('/api/settings')) return json(200, LAYER)
    if (url === '/api/conversations') return json(200, [])
    return json(404, { detail: 'Not Found' })
  })
}

let root: Root | null = null
let container: HTMLElement

async function open(path: string, server: Server) {
  window.history.replaceState(null, '', path)
  vi.stubGlobal('fetch', stand(server))
  vi.stubEnv('VITE_DATA_SOURCE', 'local')
  vi.resetModules()
  const { default: App } = await import('../App')
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(App)))
}

beforeEach(() => window.sessionStorage.clear())

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

const page = () => container.querySelector('[data-testid="login-page"]')

test('a 401 shows the sign-in page; a server with Slack offers its button and keeps the address', async () => {
  await open(`/settings?scope=${encodeURIComponent(SALES)}`, { slack: true, token: true, signedIn: false, calls: [] })
  await vi.waitFor(() => expect(page()?.querySelector('[data-testid="slack-sign-in"]')).not.toBeNull())
  const button = page()!.querySelector('[data-testid="slack-sign-in"]') as HTMLAnchorElement
  expect(button.getAttribute('href')).toBe('/auth/slack/login')
  expect(page()!.querySelector('input[type="password"]')).toBeNull()
  // Clicking leaves for Slack; the address waits to be opened once the browser is back.
  button.addEventListener('click', (e) => e.preventDefault())
  act(() => button.click())
  expect(window.sessionStorage.getItem(RETURN_KEY)).toBe(`/settings?scope=${encodeURIComponent(SALES)}`)
})

test('back from Slack at the base address, the kept address opens', async () => {
  window.sessionStorage.setItem(RETURN_KEY, `/settings?scope=${encodeURIComponent(SALES)}`)
  const server = { slack: true, token: false, signedIn: true, calls: [] }
  await open('/', server)
  expect(window.location.pathname + window.location.search).toBe(`/settings?scope=${encodeURIComponent(SALES)}`)
  await vi.waitFor(() => expect(container.querySelector('[data-testid="setting-instructions.text"]')).not.toBeNull())
  expect(window.sessionStorage.getItem(RETURN_KEY)).toBeNull()
})

test('without Slack, the admin token: a wrong one says so, the right one opens the page the person was on', async () => {
  const server = { slack: false, token: true, signedIn: false, calls: [] }
  await open(`/settings?scope=${encodeURIComponent(SALES)}`, server)
  await vi.waitFor(() => expect(page()?.querySelector('input[type="password"]')).not.toBeNull())
  expect(page()!.querySelector('[data-testid="slack-sign-in"]')).toBeNull()
  const input = page()!.querySelector('input[type="password"]') as HTMLInputElement
  const type = (value: string) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    act(() => void input.dispatchEvent(new Event('input', { bubbles: true })))
  }
  const submit = () => (page()!.querySelector('button[type="submit"]') as HTMLButtonElement).click()

  type('wrong-token')
  await act(async () => submit())
  await vi.waitFor(() => expect(page()!.querySelector('[role="alert"]')?.textContent).toBe('wrong token'))

  type('right-token')
  await act(async () => submit())
  await vi.waitFor(() => expect(container.querySelector('[data-testid="setting-instructions.text"]')).not.toBeNull())
  expect(page()).toBeNull()
  expect(window.location.pathname + window.location.search).toBe(`/settings?scope=${encodeURIComponent(SALES)}`)
  expect(server.calls).toContain(`GET /api/settings?scope=${encodeURIComponent(SALES)}`)
})

test('a server that takes only a bearer header says so', async () => {
  await open('/', { slack: false, token: false, signedIn: false, calls: [] })
  await vi.waitFor(() => expect(page()?.textContent).toContain('Authorization: Bearer'))
  expect(page()!.querySelector('form')).toBeNull()
})
