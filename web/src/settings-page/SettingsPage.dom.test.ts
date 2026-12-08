// @vitest-environment jsdom
//
// The settings page (settings ticket 160) against a stand-in of the server's settings API: each
// value's source, a locked key greyed out and not editable, what the person may not change read
// only, the deployment's keys and data sources shown only; the files and the store disagreeing,
// and who may take the files' values; a save and the server's refusal; a layer's history.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, test, vi } from 'vitest'

import type { AccountSource, Change, Layer, Me, SettingRow } from '../data/source'
import { SettingsPage } from './SettingsPage'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const SALES = 'channel:slack:T0ACME001:C0SALES01'
const ALICE: Me = { user: 'slack:U0ALICE01', workspace: 'workspace:slack:T0ACME001', org_admin: false }
const ROOT: Me = { user: 'slack:U0ROOT001', workspace: 'workspace:slack:T0ACME001', org_admin: true }

const row = (key: string, patch: Partial<SettingRow>): SettingRow => ({
  key,
  value: null,
  source: null,
  locked: false,
  editable: false,
  resettable: false,
  kind: 'access',
  type: 'str',
  choices: [],
  ...patch,
})

const KEYS: SettingRow[] = [
  row('roles.main', { value: 'deepseek-flash', source: 'default', choices: ['deepseek-flash', 'deepseek-v4-pro'] }),
  row('limits.effort', { value: 'high', source: 'org', kind: 'behavior', editable: true }),
  row('instructions.text', { value: 'Answer in euros.', source: 'channel', kind: 'behavior', editable: true, resettable: true }),
  row('limits.max_turns.query', { value: 50, source: 'file', type: 'int', editable: true }),
  row('sandbox.network', { value: false, source: 'policy', locked: true, type: 'bool' }),
  row('server.port', { value: 8765, source: 'default', kind: 'deployment', type: 'int' }),
]

const layer = (scope: string, patch: Partial<Layer> = {}): Layer => ({
  scope,
  keys: KEYS,
  sources: [
    { name: 'shop', kind: 'duckdb', read_only: true, open: true },
    { name: 'warehouse', kind: 'postgres', read_only: false, open: false },
  ],
  mismatches: [],
  errors: [],
  ...patch,
})

const HISTORY: Change[] = [
  { user: 'slack:U0ALICE01', at: '2026-11-28T10:00:00+01:00', scope: SALES, key: 'instructions.text', before: null, after: 'Answer in euros.', secret: false },
  { user: 'slack:U0ROOT001', at: '2026-11-28T09:30:00+00:00', scope: SALES, key: 'mcp.servers.acme.env.DATA_AGENT_MCP_KEY', before: null, after: null, secret: true },
]

type Fake = AccountSource & { calls: unknown[][] }

function fakeAccount(me: Me, first: Layer, patch: Partial<AccountSource> = {}): Fake {
  const calls: unknown[][] = []
  return {
    calls,
    me: async () => me,
    methods: async () => ({ slack: false, token: true }),
    slackSignInUrl: '/auth/slack/login',
    signInWithToken: async () => {},
    onUnauthorized: () => () => {},
    settings: async (scope) => {
      calls.push(['settings', scope])
      return { ...first, scope }
    },
    writeSetting: async (scope, key, value) => {
      calls.push(['write', scope, key, value])
      return { ...first, scope, keys: first.keys.map((r) => (r.key === key ? { ...r, value, source: 'channel' } : r)) }
    },
    history: async (scope) => {
      calls.push(['history', scope])
      return HISTORY
    },
    useFile: async (scope, keys) => {
      calls.push(['useFile', scope, keys])
      return { ...first, scope, mismatches: [] }
    },
    ...patch,
  }
}

let root: Root | null = null
let container: HTMLElement

async function render(account: AccountSource, scope: string | null, onScope = (_: string) => {}) {
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(SettingsPage, { account, scope, onScope })))
  await vi.waitFor(() => expect(container.querySelector('[data-testid="setting-roles.main"]')).not.toBeNull())
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
})

const line = (key: string) => container.querySelector(`[data-testid="setting-${key}"]`) as HTMLElement
const sourceOf = (key: string) => line(key).querySelector('[data-testid="setting-source"]')!.textContent
const editorOf = (key: string) => line(key).querySelector('input, select, textarea')

function setValue(element: Element, value: string) {
  const proto = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(element, value)
  act(() => void element.dispatchEvent(new Event(element instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true })))
}

describe("a layer's keys", () => {
  test('each value names where it comes from', async () => {
    await render(fakeAccount(ALICE, layer(SALES)), SALES)
    expect(sourceOf('roles.main')).toBe('code default')
    expect(sourceOf('limits.effort')).toBe('database: organisation layer')
    expect(sourceOf('instructions.text')).toBe('database: channel layer')
    expect(sourceOf('limits.max_turns.query')).toBe('config file')
    expect(sourceOf('sandbox.network')).toBe('locked by [policy]')
  })

  test('a locked key is greyed out with no editor; one the person may not change is read only', async () => {
    await render(fakeAccount(ALICE, layer(SALES)), SALES)
    expect(line('sandbox.network').className).toContain('opacity-50')
    expect(line('sandbox.network').getAttribute('data-locked')).toBe('true')
    expect(editorOf('sandbox.network')).toBeNull()
    expect(line('sandbox.network').querySelector('[aria-label="locked"]')).not.toBeNull()
    expect(editorOf('roles.main')).toBeNull()
    expect(line('roles.main').textContent).toContain('deepseek-flash')
    expect(editorOf('limits.effort')).not.toBeNull()
    expect(editorOf('instructions.text')).not.toBeNull()
  })

  test("the deployment's keys are shown only, and its data sources without a connection", async () => {
    await render(fakeAccount(ALICE, layer(SALES)), SALES)
    const deployment = container.querySelector('[aria-label="Deployment"]')!
    expect(deployment.contains(line('server.port'))).toBe(true)
    expect(editorOf('server.port')).toBeNull()
    const sources = container.querySelector('[data-testid="settings-sources"]')!
    expect([...sources.querySelectorAll('tbody tr')].map((tr) => tr.textContent)).toEqual([
      'shopduckdbread onlyyes',
      'warehousepostgresread; dbt writes a schema of its ownno',
    ])
    expect(sources.querySelector('thead')!.textContent).not.toMatch(/path|url|connection|password/i)
    expect(container.querySelector('[aria-label="Data sources"]')!.textContent).toContain('ask whoever runs this server')
  })

  test('the layers a person is offered; picking one opens it', async () => {
    const picked: string[] = []
    await render(fakeAccount(ALICE, layer(SALES)), SALES, (s) => picked.push(s))
    const tabs = [...container.querySelectorAll('[aria-label="Layers"] button')]
    expect(tabs.map((b) => b.textContent)).toEqual(['Organisation', 'Workspace T0ACME001', 'Channel C0SALES01', 'Personal (you)'])
    expect(tabs[2].getAttribute('aria-current')).toBe('page')
    act(() => (tabs[0] as HTMLButtonElement).click())
    expect(picked).toEqual(['org'])
  })
})

describe('the files and the store disagreeing (S7)', () => {
  const mismatched = layer('org', { mismatches: [{ key: 'limits.effort', file: 'low', db: 'high' }] })

  test('says so; a person who is no organisation admin gets no button', async () => {
    await render(fakeAccount(ALICE, mismatched), 'org')
    const banner = container.querySelector('[data-testid="settings-mismatch"]')!
    expect(banner.textContent).toContain('limits.effort: file low, stored high')
    expect(banner.querySelector('button')).toBeNull()
  })

  test("an admin takes the files' values: the server is asked, and the notice goes", async () => {
    const account = fakeAccount(ROOT, mismatched)
    await render(account, 'org')
    const button = container.querySelector('[data-testid="settings-mismatch"] button') as HTMLButtonElement
    expect(button.textContent).toBe("Use the file's values")
    await act(async () => button.click())
    expect(account.calls).toContainEqual(['useFile', 'org', ['limits.effort']])
    expect(container.querySelector('[data-testid="settings-mismatch"]')).toBeNull()
  })
})

describe('a save', () => {
  test('writes the key as its type reads, and shows the layer as the server answers', async () => {
    const account = fakeAccount(ALICE, layer(SALES))
    await render(account, SALES)
    setValue(editorOf('limits.max_turns.query')!, '12')
    await act(async () => (line('limits.max_turns.query').querySelector('button[type="submit"]') as HTMLButtonElement).click())
    expect(account.calls).toContainEqual(['write', SALES, 'limits.max_turns.query', 12])
    expect(sourceOf('limits.max_turns.query')).toBe('database: channel layer')
    // The history is read again after the change.
    expect(account.calls.filter((c) => c[0] === 'history')).toHaveLength(2)
  })

  test("the server's refusal (403, 422) shows its detail", async () => {
    const detail = 'sandbox.network: channel:slack:… sets it, but the config\'s [policy] locks it'
    const account = fakeAccount(ALICE, layer(SALES), { writeSetting: async () => Promise.reject(new Error(detail)) })
    await render(account, SALES)
    setValue(editorOf('instructions.text')!, 'Euros only.')
    await act(async () => (line('instructions.text').querySelector('button[type="submit"]') as HTMLButtonElement).click())
    expect(line('instructions.text').querySelector('[role="alert"]')!.textContent).toBe(detail)
  })

  test('a value of the wrong type is not sent', async () => {
    const account = fakeAccount(ALICE, layer(SALES))
    await render(account, SALES)
    setValue(editorOf('limits.max_turns.query')!, 'many')
    await act(async () => (line('limits.max_turns.query').querySelector('button[type="submit"]') as HTMLButtonElement).click())
    expect(account.calls.some((c) => c[0] === 'write')).toBe(false)
    expect(line('limits.max_turns.query').querySelector('[role="alert"]')!.textContent).toContain('a whole number')
  })

  test("Reset takes the layer's own value away", async () => {
    const account = fakeAccount(ALICE, layer(SALES))
    await render(account, SALES)
    const reset = [...line('instructions.text').querySelectorAll('button')].find((b) => b.textContent === 'Reset') as HTMLButtonElement
    await act(async () => reset.click())
    expect(account.calls).toContainEqual(['write', SALES, 'instructions.text', null])
    // A key the layer does not set has nothing to reset.
    expect([...line('limits.effort').querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Save'])
  })

  test('a stored value the policy refuses is named, so it can be fixed', async () => {
    const detail = 'limits.max_budget_usd: 5 is over policy.max_budget_usd (2, /srv/config.toml)'
    await render(fakeAccount(ROOT, layer('org', { errors: [{ key: 'limits.max_budget_usd', detail }] })), 'org')
    expect(container.querySelector('[data-testid="settings-error"]')!.textContent).toContain(detail)
  })

  test('a locked key the layer still stores can be taken away, though not edited', async () => {
    const keys = KEYS.map((r) => (r.key === 'sandbox.network' ? { ...r, resettable: true } : r))
    const account = fakeAccount(ROOT, layer('org', { keys }))
    await render(account, 'org')
    expect(editorOf('sandbox.network')).toBeNull()
    const reset = line('sandbox.network').querySelector('button') as HTMLButtonElement
    expect(reset.textContent).toBe('Reset')
    await act(async () => reset.click())
    expect(account.calls).toContainEqual(['write', 'org', 'sandbox.network', null])
  })

  test('an answer for a layer no longer on show is dropped', async () => {
    let answer: (layer: Layer) => void = () => {}
    const account = fakeAccount(ALICE, layer(SALES), { writeSetting: () => new Promise<Layer>((resolve) => (answer = resolve)) })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    const show = (scope: string) => root!.render(createElement(SettingsPage, { account, scope, onScope: () => {} }))
    await act(async () => show(SALES))
    await vi.waitFor(() => expect(line('instructions.text')).not.toBeNull())
    await act(async () => (line('instructions.text').querySelector('button[type="submit"]') as HTMLButtonElement).click())
    await act(async () => show('org'))
    await vi.waitFor(() => expect(container.querySelector('nav [aria-current="page"]')?.textContent).toBe('Organisation'))
    await act(async () => answer(layer(SALES, { keys: KEYS.map((r) => ({ ...r, value: 'from the channel' })) })))
    expect(line('limits.effort').querySelector('input')!.value).toBe('high')
  })
})

test("a layer's history, newest first; a secret's change only as changed", async () => {
  const account = fakeAccount(ALICE, layer(SALES))
  await render(account, SALES)
  await vi.waitFor(() => expect(container.querySelector('[data-testid="settings-history"]')).not.toBeNull())
  expect(account.calls).toContainEqual(['history', SALES])
  const rows = [...container.querySelectorAll('[data-testid="settings-history"] tbody tr')].map((tr) => [...tr.querySelectorAll('td')].map((td) => td.textContent))
  expect(rows).toEqual([
    ['2026-11-28 09:30:00 UTC', 'slack:U0ROOT001', 'mcp.servers.acme.env.DATA_AGENT_MCP_KEY', 'changed'],
    ['2026-11-28 09:00:00 UTC', 'slack:U0ALICE01', 'instructions.text', '— → Answer in euros.'],
  ])
})

test('a layer that cannot be read says why', async () => {
  const account = fakeAccount(ALICE, layer(SALES), { settings: async () => Promise.reject(new Error('you may not see the settings of user:slack:U0BOB0002')) })
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(SettingsPage, { account, scope: 'user:slack:U0BOB0002', onScope: () => {} })))
  await vi.waitFor(() => expect(container.querySelector('[role="alert"]')?.textContent).toContain('you may not see the settings of user:slack:U0BOB0002'))
})

test("a list's edit not yet saved stays when another key is saved", async () => {
  const keys = [...KEYS, row('chat.sources', { value: ['shop'], source: 'org', type: 'list[str]', editable: true })]
  // The server answers with a new layer each time: every list a new array.
  const account = fakeAccount(ALICE, layer(SALES, { keys }), { writeSetting: async () => JSON.parse(JSON.stringify(layer(SALES, { keys }))) as Layer })
  await render(account, SALES)
  setValue(editorOf('chat.sources')!, 'shop\nwarehouse')
  await act(async () => (line('limits.effort').querySelector('button[type="submit"]') as HTMLButtonElement).click())
  expect((editorOf('chat.sources') as HTMLTextAreaElement).value).toBe('shop\nwarehouse')
})

test("a value the server changes shows in the editor", async () => {
  const keys = [...KEYS, row('chat.sources', { value: ['shop'], source: 'org', type: 'list[str]', editable: true })]
  const changed = keys.map((r) => (r.key === 'chat.sources' ? { ...r, value: ['warehouse'] } : r))
  const account = fakeAccount(ALICE, layer(SALES, { keys }), { writeSetting: async () => layer(SALES, { keys: changed }) })
  await render(account, SALES)
  await act(async () => (line('limits.effort').querySelector('button[type="submit"]') as HTMLButtonElement).click())
  expect((editorOf('chat.sources') as HTMLTextAreaElement).value).toBe('warehouse')
})

test('a screen reader hears which key a button is for, and why a key is read only', async () => {
  await render(fakeAccount(ALICE, layer(SALES)), SALES)
  const labels = [...line('instructions.text').querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))
  expect(labels).toEqual(['Save instructions.text', 'Reset instructions.text'])
  // The reason is text on the page, not only a tooltip.
  expect(line('roles.main').textContent).toContain('You may not change this here')
  expect(line('server.port').textContent).toContain('A deployment key: set in the config files')
  expect(line('sandbox.network').textContent).toContain('Locked by [policy]')
  const lock = line('sandbox.network').querySelector('[aria-label="locked"]')!
  expect(lock.getAttribute('role')).toBe('img')
  // Said once: no tooltip repeating the text a screen reader already reads.
  for (const key of ['roles.main', 'server.port', 'sandbox.network']) expect(line(key).querySelector('span.mono[title]')).toBeNull()
})

test("a long list's editor stops growing at 8 lines", async () => {
  const keys = [...KEYS, row('chat.sources', { value: Array.from({ length: 30 }, (_, i) => `db${i}`), source: 'org', type: 'list[str]', editable: true })]
  await render(fakeAccount(ALICE, layer(SALES, { keys })), SALES)
  expect((editorOf('chat.sources') as HTMLTextAreaElement).rows).toBe(8)
})

test('while a change is on its way, no other is sent: an older answer cannot undo a newer one', async () => {
  let answer: (layer: Layer) => void = () => {}
  const account = fakeAccount(ALICE, layer(SALES), { writeSetting: () => new Promise<Layer>((resolve) => (answer = resolve)) })
  await render(account, SALES)
  const save = (key: string) => line(key).querySelector('button[type="submit"]') as HTMLButtonElement
  await act(async () => save('instructions.text').click())
  expect(save('limits.effort').disabled).toBe(true)
  expect([...line('instructions.text').querySelectorAll('button')].every((b) => b.disabled)).toBe(true)
  await act(async () => answer(layer(SALES)))
  expect(save('limits.effort').disabled).toBe(false)
})

describe('the Memory section (memory ticket 180)', () => {
  const ROW = { id: 1, source: 'shop', kind: 'definition', text: 'Revenue means order amount net of refunds.' }
  const PROPOSAL = {
    id: 5,
    source: 'shop',
    kind: 'preference',
    text: 'Weeks start on Monday.',
    status: 'pending',
    previously: null,
    started_by: 'local',
    senders: ['local'],
  }

  /** A stand-in of the memory routes that records which were asked. */
  function memoryOf(asked: string[]) {
    const call =
      <T>(name: string, answer: T) =>
      async () => {
        asked.push(name)
        return answer
      }
    return {
      memories: call('memories', [ROW]),
      proposals: call('proposals', [PROPOSAL]),
      evidence: call('evidence', []),
      approve: call('approve', ROW),
      decline: call('decline', PROPOSAL),
      edit: call('edit', ROW),
      remove: call('remove', undefined),
    } as unknown as NonNullable<AccountSource['memory']>
  }

  const section = () => container.querySelector('[data-testid="memory"]') as HTMLElement | null

  test('an ordinary person sees the memories only: no queue, no buttons, and the proposals are never asked', async () => {
    const asked: string[] = []
    await render(fakeAccount(ALICE, layer(SALES), { memory: memoryOf(asked) }), SALES)
    await vi.waitFor(() => expect(section()?.textContent).toContain('Revenue means order amount net of refunds.'))
    expect(section()!.querySelector('[data-testid="memory-queue"]')).toBeNull()
    expect(section()!.querySelectorAll('button')).toHaveLength(0)
    expect(asked).toEqual(['memories'])
  })

  test("an org admin gets the queue and the memories' buttons", async () => {
    const asked: string[] = []
    await render(fakeAccount(ROOT, layer(SALES), { memory: memoryOf(asked) }), SALES)
    await vi.waitFor(() => expect(section()?.querySelector('[data-testid="memory-queue"]')).not.toBeNull())
    expect(section()!.textContent).toContain('Weeks start on Monday.')
    expect(section()!.querySelectorAll('button').length).toBeGreaterThan(0)
    expect(asked).toContain('proposals')
  })
})
