// Memory through the local data source (memory ticket 180; the routes are ticket 179's, contract 11
// of ticket 174): each call's path, method and body; a delete's 204 has no body; a refusal (409)
// fails with the server's `detail`; a run's proposals.

import { describe, expect, test } from 'vitest'

import { localSource, type EventStream } from './source'

type Call = { url: string; method: string; body: unknown }

function fakeBackend(routes: Record<string, [number, unknown]>) {
  const calls: Call[] = []
  const fetchFn = (async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const found = routes[`${method} ${url}`]
    if (!found) return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404, statusText: 'Not Found' })
    if (found[0] === 204) return new Response(null, { status: 204 })
    return new Response(JSON.stringify(found[1]), { status: found[0], headers: { 'Content-Type': 'application/json' } })
  }) as typeof fetch
  return { fetchFn, calls }
}

const openStream = (): EventStream => ({ onmessage: null, onerror: null, readyState: 1, close: () => {} })

const ACTIVE = { id: 3, source: 'shop', kind: 'definition', text: 'Revenue means order amount net of refunds.' }
const PENDING = {
  id: 7,
  run_id: 'r1',
  tool_use_id: 'toolu_1',
  source: 'shop',
  kind: 'preference',
  text: 'Weeks start on Monday.',
  evidence_refs: ['msg_1'],
  queries: {},
  replaces: null,
  status: 'pending',
  reason: null,
  previously: 'declined',
  started_by: 'local',
  senders: ['local'],
  created_at: '2026-12-08T10:00:00+00:00',
  decided_by: null,
  decided_at: null,
}

describe('memory', () => {
  test('reads the active memories and the pending proposals', async () => {
    const { fetchFn } = fakeBackend({ 'GET /api/memory': [200, { memories: [ACTIVE] }], 'GET /api/memory/proposals': [200, { proposals: [PENDING] }] })
    const memory = localSource('/api/', fetchFn, openStream).account!.memory!
    expect(await memory.memories()).toEqual([ACTIVE])
    expect(await memory.proposals()).toEqual([PENDING])
  })

  test("reads a proposal's evidence", async () => {
    const evidence = [{ ref: 'msg_1', kind: 'message', text: 'Our weeks start on Monday.', sender: 'local' }]
    const { fetchFn } = fakeBackend({ 'GET /api/memory/proposals/7/evidence': [200, { proposal: PENDING, evidence }] })
    const memory = localSource('/api/', fetchFn, openStream).account!.memory!
    expect(await memory.evidence(7)).toEqual(evidence)
  })

  test('approve, decline, edit and delete each call their route', async () => {
    const { fetchFn, calls } = fakeBackend({
      'POST /api/memory/proposals/7/approve': [200, { ...ACTIVE, id: 4 }],
      'POST /api/memory/proposals/8/decline': [200, { ...PENDING, id: 8, status: 'declined' }],
      'PUT /api/memory/3': [200, { ...ACTIVE, id: 5, text: 'Revenue is net of refunds and tax.' }],
      'DELETE /api/memory/5': [204, null],
    })
    const memory = localSource('/api/', fetchFn, openStream).account!.memory!
    await memory.approve(7)
    await memory.decline(8)
    await memory.edit(3, 'Revenue is net of refunds and tax.')
    // 204: no body to read.
    await expect(memory.remove(5)).resolves.toBeUndefined()
    expect(calls.map((c) => [c.method, c.url, c.body])).toEqual([
      ['POST', '/api/memory/proposals/7/approve', undefined],
      ['POST', '/api/memory/proposals/8/decline', undefined],
      ['PUT', '/api/memory/3', { text: 'Revenue is net of refunds and tax.' }],
      ['DELETE', '/api/memory/5', undefined],
    ])
  })

  test("a conflict fails with the server's detail", async () => {
    const detail = 'proposal 7 is not pending (declined)'
    const { fetchFn } = fakeBackend({ 'POST /api/memory/proposals/7/approve': [409, { detail }] })
    const memory = localSource('/api/', fetchFn, openStream).account!.memory!
    await expect(memory.approve(7)).rejects.toThrow(detail)
  })
})

describe("a run's proposals", () => {
  test('reads each candidate with its status', async () => {
    const unsaved = { id: null, run_id: 'a b', tool_use_id: 'toolu_2', source: 'shop', kind: 'table', text: 'x', evidence_refs: [], replaces: null, status: 'unsaved', reason: null }
    const { fetchFn, calls } = fakeBackend({ 'GET /api/runs/a%20b/memory': [200, { proposals: [unsaved] }] })
    const live = localSource('/api/', fetchFn, openStream).live!
    expect(await live.runMemory!('a b')).toEqual([unsaved])
    expect(calls.map((c) => c.url)).toEqual(['/api/runs/a%20b/memory'])
  })
})
