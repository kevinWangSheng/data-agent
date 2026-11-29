// @vitest-environment jsdom
//
// The chat's network box starts where the server's options say (`network_default`, settings ticket
// 160), and a turn the server refuses for the network (409) shows the server's reason.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, test, vi } from 'vitest'

import type { ConfigSummary, ConversationRow, LiveSource } from '../data/source'
import { Conversation } from './Conversation'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const CONFIG = { network: true } as ConfigSummary
const ROW: ConversationRow = { id: 'c1', single_run: false, created_at: null, running: false, turns: [] }

let root: Root | null = null
let container: HTMLElement

async function chat(networkDefault: boolean, send: LiveSource['send'] = async () => ({ kind: 'turn', turn: 0, run_id: 'r1' })) {
  const sent: (boolean | undefined)[] = []
  const live = {
    options: async () => ({ data_sources: [], task_types: ['query'], config: CONFIG, network_default: networkDefault }),
    conversation: async () => ROW,
    conversations: async () => [ROW],
    events: async () => [],
    follow: () => () => {},
    send: (id: string, text: string, network?: boolean) => {
      sent.push(network)
      return send(id, text, network)
    },
  } as unknown as LiveSource
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(Conversation, { live, id: 'c1', runHref: (r: string) => `/runs/${r}`, onGo: () => {}, onActivity: () => {} })))
  await vi.waitFor(() => expect(container.querySelector('[data-testid="chat-network"]')).not.toBeNull())
  return sent
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
})

const box = () => container.querySelector('[data-testid="chat-network"]') as HTMLInputElement

async function say(text: string) {
  const input = container.querySelector('[data-testid="chat-input"]') as HTMLTextAreaElement
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, text)
  act(() => void input.dispatchEvent(new Event('input', { bubbles: true })))
  await act(async () => (container.querySelector('[data-testid="chat-send"]') as HTMLButtonElement).click())
}

test('network_default false: the box starts off and a turn asks for none', async () => {
  const sent = await chat(false)
  await vi.waitFor(() => expect(box().checked).toBe(false))
  await say('How many orders?')
  expect(sent).toEqual([false])
})

test('network_default true: the box starts on', async () => {
  const sent = await chat(true)
  await vi.waitFor(() => expect(box().checked).toBe(true))
  await say('How many orders?')
  expect(sent).toEqual([true])
})

test("the server's 409 detail is shown", async () => {
  const detail = "this server's runs have no network (no WebSearch or WebFetch, no network in the sandbox)"
  await chat(false, async () => Promise.reject(new Error(detail)))
  await act(async () => box().click())
  await say('Search the web')
  expect(container.querySelector('[role="alert"]')?.textContent).toBe(detail)
})
