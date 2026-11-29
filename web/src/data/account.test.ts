// The account and the settings through the local data source (settings ticket 160): a 401 of an
// `/api` call is a sign-out the app hears of, a wrong admin token is not; the settings routes and
// their bodies; where the network box starts.

import { describe, expect, test, vi } from 'vitest'

import { localSource, networkDefault, Unauthorized, type EventStream, type RunOptions } from './source'

type Call = { url: string; method: string; body: unknown }

function fakeBackend(routes: Record<string, [number, unknown]>) {
  const calls: Call[] = []
  const fetchFn = (async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const found = routes[`${method} ${url}`]
    if (!found) return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404, statusText: 'Not Found' })
    return new Response(JSON.stringify(found[1]), { status: found[0], headers: { 'Content-Type': 'application/json' } })
  }) as typeof fetch
  return { fetchFn, calls }
}

const openStream = (): EventStream => ({ onmessage: null, onerror: null, readyState: 1, close: () => {} })

const SALES = 'channel:slack:T0ACME001:C0SALES01'
const scoped = `?scope=${encodeURIComponent(SALES)}`

describe('signing in', () => {
  test('a 401 of an /api call tells the listeners and fails as Unauthorized', async () => {
    const detail = 'sign in (a session cookie) or send Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN>'
    const { fetchFn } = fakeBackend({ 'GET /api/conversations': [401, { detail }], 'GET /api/runs': [500, { detail: 'boom' }] })
    const source = localSource('/api/', fetchFn, openStream)
    const heard = vi.fn()
    const stop = source.account!.onUnauthorized(heard)
    await expect(source.live!.conversations()).rejects.toBeInstanceOf(Unauthorized)
    await expect(source.live!.conversations()).rejects.toThrow(detail)
    expect(heard).toHaveBeenCalledTimes(2)
    // Another failure is no sign-out.
    await expect(source.history()).rejects.toThrow('boom')
    expect(heard).toHaveBeenCalledTimes(2)
    stop()
    await expect(source.live!.conversations()).rejects.toThrow(detail)
    expect(heard).toHaveBeenCalledTimes(2)
  })

  test("a wrong admin token is the form's to show, not a sign-out", async () => {
    const { fetchFn, calls } = fakeBackend({ 'POST /auth/token': [401, { detail: 'wrong token' }], 'GET /auth/methods': [200, { slack: false, token: true }] })
    const account = localSource('/api/', fetchFn, openStream).account!
    const heard = vi.fn()
    account.onUnauthorized(heard)
    expect(await account.methods()).toEqual({ slack: false, token: true })
    await expect(account.signInWithToken('nope')).rejects.toThrow('wrong token')
    expect(heard).not.toHaveBeenCalled()
    expect(calls.at(-1)).toEqual({ url: '/auth/token', method: 'POST', body: { token: 'nope' } })
    expect(account.slackSignInUrl).toBe('/auth/slack/login')
  })

  test('the sign-in routes sit beside the API under any base', () => {
    const account = localSource('/app/api/', fakeBackend({}).fetchFn, openStream).account!
    expect(account.slackSignInUrl).toBe('/app/auth/slack/login')
  })
})

describe('the settings routes', () => {
  test('a layer, a write, the history, the files values', async () => {
    const layer = { scope: SALES, keys: [], sources: [], mismatches: [] }
    const { fetchFn, calls } = fakeBackend({
      [`GET /api/settings${scoped}`]: [200, layer],
      [`PUT /api/settings${scoped}`]: [200, layer],
      [`GET /api/settings/history${scoped}`]: [200, []],
      [`POST /api/settings/use-file${scoped}`]: [200, layer],
      'GET /api/me': [200, { user: null, workspace: null, org_admin: true }],
    })
    const account = localSource('/api/', fetchFn, openStream).account!
    expect(await account.settings(SALES)).toEqual(layer)
    expect(await account.writeSetting(SALES, 'instructions.text', null)).toEqual(layer)
    expect(await account.history(SALES)).toEqual([])
    expect(await account.useFile(SALES, ['limits.effort'])).toEqual(layer)
    expect((await account.me()).org_admin).toBe(true)
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['GET', `/api/settings${scoped}`, undefined],
      ['PUT', `/api/settings${scoped}`, { key: 'instructions.text', value: null }],
      ['GET', `/api/settings/history${scoped}`, undefined],
      ['POST', `/api/settings/use-file${scoped}`, { keys: ['limits.effort'] }],
      ['GET', '/api/me', undefined],
    ])
  })

  test("a 403's detail is the failure's message", async () => {
    const detail = `you may not change roles.main in ${SALES}`
    const { fetchFn } = fakeBackend({ [`PUT /api/settings${scoped}`]: [403, { detail }] })
    await expect(localSource('/api/', fetchFn, openStream).account!.writeSetting(SALES, 'roles.main', 'x')).rejects.toThrow(detail)
  })
})

test("the network box starts at the server's network_default, else its switch", () => {
  const config = { network: true } as RunOptions['config']
  expect(networkDefault({ data_sources: [], task_types: [], config, network_default: false })).toBe(false)
  expect(networkDefault({ data_sources: [], task_types: [], config })).toBe(true)
})
