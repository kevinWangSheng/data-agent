// @vitest-environment jsdom
//
// The settings page's Memory section (memory ticket 180; decisions M12-M14, M22) against a stand-in
// of the memory routes: an ordinary person sees the active memories only, no queue and no buttons;
// an org admin sees the queue (source, kind, text, evidence, the "previously declined / deleted"
// mark, who started the run and who sent the cited messages) and approves, declines, edits and
// deletes, each through its route; a refusal's detail (409) is shown.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, test, vi } from 'vitest'

import type { Evidence, MemoryRow, MemorySource, Proposal } from '../data/source'
import { MemorySection } from './MemorySection'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const REVENUE: MemoryRow = { id: 3, source: 'shop', kind: 'definition', text: 'Revenue means order amount net of refunds.' }
const CUSTOMER: MemoryRow = { id: 4, source: 'crm', kind: 'pitfall', text: 'Customer ids are case sensitive.' }
const ADMIN_ROWS: MemoryRow[] = [
  { ...REVENUE, replaces: null, proposal_id: 1, created_by: 'slack:U0ROOT001', created_at: '2026-12-08T09:00:00+00:00' },
  { ...CUSTOMER, replaces: null, proposal_id: null, created_by: 'local', created_at: '2026-12-08T09:30:00+00:00' },
]

const proposal = (patch: Partial<Proposal>): Proposal => ({
  id: 7,
  run_id: 'run-1',
  tool_use_id: 'toolu_1',
  source: 'shop',
  kind: 'preference',
  text: 'Weeks start on Monday.',
  evidence_refs: ['msg_1', 'query_1'],
  queries: { query_1: 'shop' },
  replaces: null,
  status: 'pending',
  reason: null,
  previously: null,
  started_by: 'slack:U0ALICE01',
  senders: ['slack:U0ALICE01', 'local'],
  created_at: '2026-12-08T10:00:00+00:00',
  decided_by: null,
  decided_at: null,
  ...patch,
})

const WEEKS = proposal({})
const FISCAL = proposal({ id: 8, kind: 'definition', text: 'The fiscal year starts in April.', previously: 'declined', started_by: 'local', senders: ['local'] })
const REFUNDS = proposal({ id: 9, kind: 'table', text: 'Refunds live in shop.refunds.', previously: 'deleted' })

const EVIDENCE: Evidence[] = [
  { ref: 'msg_1', kind: 'message', text: 'Our weeks start on Monday.', sender: 'local' },
  { ref: 'query_1', kind: 'query', sql: 'select 1', source: 'shop', result: '1 row' },
]

type Fake = MemorySource & { calls: unknown[][] }

function fakeMemory(rows: MemoryRow[], queue: Proposal[], patch: Partial<MemorySource> = {}): Fake {
  const calls: unknown[][] = []
  return {
    calls,
    memories: async () => {
      calls.push(['memories'])
      return rows
    },
    proposals: async () => {
      calls.push(['proposals'])
      return queue
    },
    evidence: async (id) => {
      calls.push(['evidence', id])
      return EVIDENCE
    },
    approve: async (id) => {
      calls.push(['approve', id])
      return { id: 10, source: 'shop', kind: 'preference', text: 'Weeks start on Monday.' }
    },
    decline: async (id) => {
      calls.push(['decline', id])
      return { ...WEEKS, id, status: 'declined' }
    },
    edit: async (id, text) => {
      calls.push(['edit', id, text])
      return { ...REVENUE, id: 11, text }
    },
    remove: async (id) => {
      calls.push(['remove', id])
    },
    ...patch,
  }
}

let root: Root | null = null
let container: HTMLElement

async function render(memory: MemorySource, admin: boolean) {
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(MemorySection, { memory, admin })))
  await vi.waitFor(() => expect(container.querySelector('[data-testid="memory-active"]')).not.toBeNull())
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
})

const q = (selector: string) => container.querySelector(selector)
const all = (selector: string) => [...container.querySelectorAll(selector)] as HTMLElement[]
const memoryLine = (id: number) => q(`[data-testid="memory-${id}"]`) as HTMLElement
const proposalCard = (id: number) => q(`[data-testid="proposal-${id}"]`) as HTMLElement
const button = (within: HTMLElement, name: string) => [...within.querySelectorAll('button')].find((b) => b.textContent?.trim() === name) as HTMLButtonElement | undefined

async function click(element: HTMLElement | undefined) {
  expect(element).toBeDefined()
  await act(async () => element!.click())
}

describe('an ordinary person', () => {
  test('sees the active memories by data source, and no queue or buttons', async () => {
    const memory = fakeMemory([REVENUE, CUSTOMER], [WEEKS])
    await render(memory, false)
    expect(memoryLine(3).textContent).toContain('Revenue means order amount net of refunds.')
    expect(memoryLine(3).textContent).toContain('definition')
    expect(all('[data-testid="memory-source"]').map((e) => e.textContent)).toEqual(['crm', 'shop'])
    expect(q('[data-testid="memory-queue"]')).toBeNull()
    expect(all('[data-testid="memory-active"] button')).toEqual([])
    // The queue is an org admin's: it is not asked for.
    expect(memory.calls).toEqual([['memories']])
  })

  test('no memory yet says so', async () => {
    await render(fakeMemory([], []), false)
    expect(q('[data-testid="memory-active"]')!.textContent).toContain('No memory yet')
  })
})

describe('an org admin', () => {
  test("the queue shows each proposal's connection, kind, text, people and earlier fate", async () => {
    await render(fakeMemory(ADMIN_ROWS, [WEEKS, FISCAL, REFUNDS]), true)
    await vi.waitFor(() => expect(proposalCard(7)).not.toBeNull())
    const weeks = proposalCard(7).textContent
    expect(weeks).toContain('shop')
    expect(weeks).toContain('preference')
    expect(weeks).toContain('Weeks start on Monday.')
    expect(proposalCard(7).querySelector('[data-testid="proposal-started-by"]')!.textContent).toBe('slack:U0ALICE01')
    expect(proposalCard(7).querySelector('[data-testid="proposal-senders"]')!.textContent).toBe('slack:U0ALICE01, local / token')
    expect(proposalCard(7).querySelector('[data-testid="proposal-previously"]')).toBeNull()
    // Local mode and the admin token show as one (M14).
    expect(proposalCard(8).querySelector('[data-testid="proposal-started-by"]')!.textContent).toBe('local / token')
    expect(proposalCard(8).querySelector('[data-testid="proposal-previously"]')!.textContent).toBe('previously declined')
    expect(proposalCard(9).querySelector('[data-testid="proposal-previously"]')!.textContent).toBe('previously deleted')
    // Who made an active memory.
    expect(memoryLine(4).textContent).toContain('local / token')
  })

  test('a pending proposal cannot be edited (M12)', async () => {
    await render(fakeMemory(ADMIN_ROWS, [WEEKS]), true)
    await vi.waitFor(() => expect(proposalCard(7)).not.toBeNull())
    expect([...proposalCard(7).querySelectorAll('button')].map((b) => b.textContent?.trim())).toEqual(['Evidence', 'Approve', 'Decline'])
    expect(proposalCard(7).querySelector('textarea, input')).toBeNull()
  })

  test("the evidence view shows the cited messages and queries", async () => {
    const memory = fakeMemory(ADMIN_ROWS, [WEEKS])
    await render(memory, true)
    await vi.waitFor(() => expect(proposalCard(7)).not.toBeNull())
    await click(button(proposalCard(7), 'Evidence'))
    await vi.waitFor(() => expect(proposalCard(7).querySelector('[data-testid="evidence"]')).not.toBeNull())
    const shown = proposalCard(7).querySelector('[data-testid="evidence"]')!.textContent
    expect(shown).toContain('Our weeks start on Monday.')
    expect(shown).toContain('local / token')
    expect(shown).toContain('select 1')
    expect(shown).toContain('1 row')
    expect(memory.calls).toContainEqual(['evidence', 7])
  })

  test('approve and decline call their routes and read the lists again', async () => {
    const memory = fakeMemory(ADMIN_ROWS, [WEEKS, FISCAL])
    await render(memory, true)
    await vi.waitFor(() => expect(proposalCard(7)).not.toBeNull())
    memory.calls.length = 0
    await click(button(proposalCard(7), 'Approve'))
    await vi.waitFor(() => expect(memory.calls).toEqual([['approve', 7], ['memories'], ['proposals']]))
    memory.calls.length = 0
    await click(button(proposalCard(8), 'Decline'))
    await vi.waitFor(() => expect(memory.calls).toEqual([['decline', 8], ['memories'], ['proposals']]))
  })

  test('delete calls its route', async () => {
    const memory = fakeMemory(ADMIN_ROWS, [])
    await render(memory, true)
    memory.calls.length = 0
    await click(button(memoryLine(3), 'Delete'))
    await vi.waitFor(() => expect(memory.calls).toEqual([['remove', 3], ['memories'], ['proposals']]))
  })

  test('edit replaces the memory with the new text', async () => {
    const memory = fakeMemory(ADMIN_ROWS, [])
    await render(memory, true)
    memory.calls.length = 0
    await click(button(memoryLine(3), 'Edit'))
    const box = memoryLine(3).querySelector('textarea') as HTMLTextAreaElement
    expect(box.value).toBe('Revenue means order amount net of refunds.')
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(box, 'Revenue is net of refunds and tax.')
    act(() => void box.dispatchEvent(new Event('input', { bubbles: true })))
    await click(button(memoryLine(3), 'Save'))
    await vi.waitFor(() => expect(memory.calls).toEqual([['edit', 3, 'Revenue is net of refunds and tax.'], ['memories'], ['proposals']]))
  })

  test("a refusal's detail (409) is shown", async () => {
    const detail = 'the shop section would pass its capacity (6 KB or 40 lines)'
    const memory = fakeMemory(ADMIN_ROWS, [WEEKS], { approve: async () => Promise.reject(new Error(detail)) })
    await render(memory, true)
    await vi.waitFor(() => expect(proposalCard(7)).not.toBeNull())
    await click(button(proposalCard(7), 'Approve'))
    await vi.waitFor(() => expect(q('[data-testid="memory-error"]')?.textContent).toContain(detail))
    expect(q('[data-testid="memory-error"]')!.getAttribute('role')).toBe('alert')
  })

  test('an empty queue says so', async () => {
    await render(fakeMemory(ADMIN_ROWS, []), true)
    await vi.waitFor(() => expect(q('[data-testid="memory-queue"]')!.textContent).toContain('No proposal is waiting'))
  })
})
