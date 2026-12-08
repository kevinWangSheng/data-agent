// @vitest-environment jsdom
//
// After a chat turn ends, the page reads the run's memory candidates (memory ticket 180, decision
// M9) and says of each whether the proposal was saved: stored for an admin's approval, or not
// (a duplicate, refused with the server's reason, or dropped with a turn that did not end well).
// A running turn is not asked; a turn that proposed nothing shows nothing.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, test, vi } from 'vitest'

import type { ConfigSummary, ConversationRow, LiveSource, RunProposal } from '../data/source'
import type { RunEvent } from '../run-view/model'
import { Conversation } from './Conversation'
import { ProposalStatus } from './ProposalStatus'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const CONFIG = { network: false } as ConfigSummary
const RESULT = { seq: 1, type: 'result', ts: '2026-12-08T10:00:00Z', subtype: 'success', is_error: false } as RunEvent

const row = (status: 'success' | 'failure' | 'running'): ConversationRow => ({
  id: 'c1',
  single_run: false,
  created_at: null,
  running: status === 'running',
  turns: [{ turn: 0, run_id: 'r1', message: 'Our weeks start on Monday. How many orders last week?', steers: [], status }],
})

const proposal = (patch: Partial<RunProposal>): RunProposal => ({
  id: 7,
  run_id: 'r1',
  source: 'shop',
  kind: 'preference',
  text: 'Weeks start on Monday.',
  status: 'pending',
  reason: null,
  ...patch,
})

let root: Root | null = null
let container: HTMLElement

async function chat(status: 'success' | 'failure' | 'running', proposals: RunProposal[]) {
  const asked: string[] = []
  const live = {
    options: async () => ({ data_sources: [], task_types: ['query'], config: CONFIG, network_default: false }),
    conversation: async () => row(status),
    conversations: async () => [row(status)],
    events: async () => (status === 'success' ? [RESULT] : []),
    follow: () => () => {},
    runMemory: async (runId: string) => {
      asked.push(runId)
      return proposals
    },
  } as unknown as LiveSource
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(Conversation, { live, id: 'c1', runHref: (r: string) => `/runs/${r}`, onGo: () => {}, onActivity: () => {} })))
  await vi.waitFor(() => expect(container.querySelector('[data-testid="turn"]')).not.toBeNull())
  return asked
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
})

const status = () => container.querySelector('[data-testid="memory-status"]')
const lines = () => [...container.querySelectorAll('[data-testid="memory-proposal"]')].map((e) => e.textContent)

test('a saved proposal says so, waiting for approval', async () => {
  const asked = await chat('success', [proposal({})])
  await vi.waitFor(() => expect(status()).not.toBeNull())
  expect(asked).toContain('r1')
  expect(lines()).toHaveLength(1)
  expect(lines()[0]).toContain('Proposal saved')
  expect(lines()[0]).toContain('Weeks start on Monday.')
  expect(lines()[0]).toContain("waiting for an organisation admin's approval")
})

test('a duplicate or a refused proposal was not saved, with the reason', async () => {
  await chat('success', [proposal({ id: 8, status: 'duplicate' }), proposal({ id: 9, status: 'rejected', reason: 'query_3 is not a successful query of shop' })])
  await vi.waitFor(() => expect(lines()).toHaveLength(2))
  expect(lines()[0]).toContain('Proposal not saved')
  expect(lines()[0]).toContain('already')
  expect(lines()[1]).toContain('Proposal not saved')
  expect(lines()[1]).toContain('query_3 is not a successful query of shop')
})

test("a failed turn's candidates were not saved", async () => {
  await chat('failure', [proposal({ id: null, status: 'unsaved' })])
  await vi.waitFor(() => expect(lines()).toHaveLength(1))
  expect(lines()[0]).toContain('Proposal not saved')
  expect(lines()[0]).toContain('did not finish')
})

test('a turn that proposed nothing shows nothing', async () => {
  const asked = await chat('success', [])
  await vi.waitFor(() => expect(asked).toContain('r1'))
  expect(status()).toBeNull()
})

test('a running turn is not asked', async () => {
  const asked = await chat('running', [proposal({})])
  // Give any effect time to run.
  await act(async () => new Promise((r) => setTimeout(r, 20)))
  expect(asked).toEqual([])
  expect(status()).toBeNull()
})

test("a successful turn's candidates not stored yet are read again", async () => {
  // The second read answers only when the test says so: what shows meanwhile does not hang on timing.
  let stored: (rows: RunProposal[]) => void = () => {}
  let n = 0
  const load = async () => (n++ === 0 ? [proposal({ id: null, status: 'unsaved' })] : new Promise<RunProposal[]>((r) => (stored = r)))
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(ProposalStatus, { runId: 'r1', status: 'success', load, retryMs: 5 })))
  // Not stored yet: being checked, not "not saved".
  expect(lines()[0]).toContain('Checking…')
  expect(lines()[0]).not.toContain('Proposal not saved')
  // The read again comes after `retryMs`.
  await vi.waitFor(() => expect(n).toBe(2))
  expect(lines()[0]).toContain('Checking…')
  await act(async () => stored([proposal({})]))
  expect(lines()[0]).toContain('Proposal saved')
  expect(n).toBe(2)
})

test("a successful turn's candidate still not stored after the last read was not saved", async () => {
  let n = 0
  const load = async () => {
    n++
    return [proposal({ id: null, status: 'unsaved' })]
  }
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(ProposalStatus, { runId: 'r1', status: 'success', load, retryMs: 1 })))
  // Waits of 1, 2, 4, 8, 16 and 32 ms.
  await vi.waitFor(() => expect(lines()[0]).toContain('Proposal not saved'))
  expect(n).toBe(7)
})

test('a failed read shows nothing', async () => {
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  const load = async () => Promise.reject(new Error('404 Not Found'))
  await act(async () => root!.render(createElement(ProposalStatus, { runId: 'r1', status: 'success', load, retryMs: 5 })))
  await act(async () => new Promise((r) => setTimeout(r, 20)))
  expect(status()).toBeNull()
})

test('a read that fails after an unsaved answer is read again, not taken for "not saved"', async () => {
  let n = 0
  const load = async () => {
    n++
    if (n === 1) return [proposal({ id: null, status: 'unsaved' })]
    if (n === 2) throw new Error('502 Bad Gateway')
    return [proposal({})]
  }
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(ProposalStatus, { runId: 'r1', status: 'success', load, retryMs: 1 })))
  await vi.waitFor(() => expect(lines()[0]).toContain('Proposal saved'))
  expect(n).toBe(3)
  expect(lines()[0]).not.toContain('not saved')
})

test('when the last read fails, an unsaved candidate is not confirmed, never "not saved"', async () => {
  let n = 0
  const load = async () => {
    n++
    if (n === 1) return [proposal({ id: null, status: 'unsaved' })]
    throw new Error('502 Bad Gateway')
  }
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(ProposalStatus, { runId: 'r1', status: 'success', load, retryMs: 1 })))
  // Waits of 1, 2, 4, 8, 16 and 32 ms.
  await vi.waitFor(() => expect(lines()[0]).toContain('Could not confirm'))
  expect(n).toBe(7)
  expect(lines()[0]).not.toContain('not saved')
})
