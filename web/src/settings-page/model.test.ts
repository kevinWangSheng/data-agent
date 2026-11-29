import { describe, expect, test } from 'vitest'

import { keepReturn, takeReturn } from './LoginPage'
import { changeText, editText, parseValue, sourceLabel, tabsFor } from './model'
import { isSettingsPath, readScope, settingsUrl } from './SettingsPage'

const ALICE = { user: 'slack:U0ALICE01', workspace: 'workspace:slack:T0ACME001', org_admin: false }
const SALES = 'channel:slack:T0ACME001:C0SALES01'

describe('where a value comes from (spec S7)', () => {
  test('code default, file, which database layer, locked', () => {
    expect(sourceLabel({ source: 'default', locked: false })).toBe('code default')
    expect(sourceLabel({ source: 'file', locked: false })).toBe('config file')
    expect(sourceLabel({ source: 'org', locked: false })).toBe('database: organisation layer')
    expect(sourceLabel({ source: 'workspace', locked: false })).toBe('database: workspace layer')
    expect(sourceLabel({ source: 'channel', locked: false })).toBe('database: channel layer')
    expect(sourceLabel({ source: 'user', locked: false })).toBe('database: personal layer')
    expect(sourceLabel({ source: 'policy', locked: true })).toBe('locked by [policy]')
    expect(sourceLabel({ source: 'env:DATA_AGENT_MODEL', locked: false })).toBe('environment DATA_AGENT_MODEL')
    expect(sourceLabel({ source: null, locked: false })).toBe('not set')
  })
})

describe('the layers a person is offered', () => {
  test("a Slack member: the org, their workspace, the channel the address names, their own", () => {
    expect(tabsFor(ALICE, SALES).map((t) => t.scope)).toEqual(['org', ALICE.workspace, SALES, 'user:slack:U0ALICE01'])
    expect(tabsFor(ALICE, 'org').map((t) => t.label)).toEqual(['Organisation', 'Workspace T0ACME001', 'Personal (you)'])
  })

  test('the admin token and local mode: the org, and any layer the address names', () => {
    const admin = { user: null, workspace: null, org_admin: true }
    expect(tabsFor(admin, null).map((t) => t.scope)).toEqual(['org'])
    expect(tabsFor(admin, 'user:slack:U0BOB0002').map((t) => t.scope)).toEqual(['org', 'user:slack:U0BOB0002'])
  })
})

describe('the editor reads its text back as the key types it', () => {
  test('numbers, booleans, lists, text; empty takes the value away', () => {
    expect(parseValue('int', '12')).toBe(12)
    expect(() => parseValue('int', '1.5')).toThrow('a whole number')
    expect(parseValue('number', '0.5')).toBe(0.5)
    expect(() => parseValue('number', 'lots')).toThrow('a number')
    expect(parseValue('bool', 'false')).toBe(false)
    expect(parseValue('list[str]', 'shop\nwarehouse\n')).toEqual(['shop', 'warehouse'])
    expect(parseValue('str', 'Answer in euros.')).toBe('Answer in euros.')
    expect(parseValue('str', '  ')).toBeNull()
    // An empty list stays one (it opens nothing); an unset list stays unset.
    expect(parseValue('list[str]', '', [])).toEqual([])
    expect(parseValue('list[str]', ' ', ['shop'])).toEqual([' '])
    expect(parseValue('list[str]', '', null)).toBeNull()
    expect(editText(['a', 'b'])).toBe('a\nb')
  })

  test('a list goes through the editor as it is: commas and spaces in an item stay', () => {
    const args = ['--header', 'Accept: application/json,text/plain', '', '  indented ']
    expect(parseValue('list[str]', editText(args), args)).toEqual(args)
    expect(parseValue('list[path]', 'C:\\a b\r\n/x,y')).toEqual(['C:\\a b', '/x,y'])
    expect(editText(null)).toBe('')
  })

  test('a list whose last item is empty, or whose items are all blank, comes back the same', () => {
    for (const value of [['a', ''], [''], [' '], ['', ''], ['a', ' '], []]) {
      expect(parseValue('list[str]', editText(value), value)).toEqual(value)
    }
  })
})

test("a secret's change shows only that it changed (S9)", () => {
  const change = { user: 'slack:U0ROOT001', at: '2026-11-28T10:00:00+00:00', scope: 'org', key: 'k', before: null, after: null }
  expect(changeText({ ...change, secret: true })).toBe('changed')
  expect(changeText({ ...change, before: 'low', after: 'high', secret: false })).toBe('low → high')
  expect(changeText({ ...change, after: ['shop'], secret: false })).toBe('— → shop')
})

test("the page's address names the layer", () => {
  expect(settingsUrl(SALES, '/')).toBe('/settings?scope=channel%3Aslack%3AT0ACME001%3AC0SALES01')
  expect(settingsUrl(null, '/app/')).toBe('/app/settings')
  expect(isSettingsPath('/settings', '/')).toBe(true)
  expect(isSettingsPath('/settingsx', '/')).toBe(false)
  expect(readScope(`?scope=${encodeURIComponent(SALES)}`)).toBe(SALES)
  expect(readScope('')).toBeNull()
})

test("the address kept across Slack's sign-in is used once, and only one of this site's", () => {
  const store = new Map<string, string>()
  const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) }
  keepReturn(storage, `/settings?scope=${SALES}`)
  expect(takeReturn(storage, '/', '/')).toBe(`/settings?scope=${SALES}`)
  expect(takeReturn(storage, '/', '/')).toBeNull()
  keepReturn(storage, '//evil.example/x')
  expect(takeReturn(storage, '/', '/')).toBeNull()
})

test("a sign-in given up leaves no address behind: one opened later opens, not the kept one", () => {
  const store = new Map<string, string>()
  const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) }
  keepReturn(storage, `/settings?scope=${SALES}`)
  // Slack's sign-in comes back to the site's root; any other address is one the person opened.
  expect(takeReturn(storage, '/', '/runs/r1')).toBeNull()
  expect(takeReturn(storage, '/', '/')).toBeNull()
})
