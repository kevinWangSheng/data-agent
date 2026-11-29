// @vitest-environment jsdom
//
// The run form's network box starts where the server's options say (`network_default`, settings
// ticket 160): off on a cloud server that does not turn the network on, on for a local one; a run
// the server refuses for the network (409) shows the server's reason.

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, test, vi } from 'vitest'

import type { ConfigSummary, LiveSource, RunOptions, Submission } from '../data/source'
import { NewRun } from './NewRun'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const CONFIG: ConfigSummary = {
  name: 'default',
  layers: { skill: true, verifiers: true, context: true },
  model: 'deepseek-flash',
  effort: null,
  max_budget_usd: 1,
  max_turns: { query: 50, dbt: 200, large: 75 },
  agent_timeout_sec: null,
  network: true,
}

let root: Root | null = null
let container: HTMLElement

async function form(options: RunOptions, submit: (s: Submission) => Promise<string> = async () => 'r1') {
  const submitted: Submission[] = []
  const live = {
    options: async () => options,
    submit: (s: Submission) => {
      submitted.push(s)
      return submit(s)
    },
  } as unknown as LiveSource
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root!.render(createElement(NewRun, { live, onStarted: () => {}, onClose: () => {} })))
  await vi.waitFor(() => expect(container.querySelector('[data-testid="new-run-config"]')).not.toBeNull())
  return submitted
}

afterEach(() => {
  act(() => root?.unmount())
  root = null
  container?.remove()
})

const box = () => container.querySelector('[data-testid="new-run-network"]') as HTMLInputElement

async function start() {
  const task = container.querySelector('textarea') as HTMLTextAreaElement
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(task, 'Count orders')
  task.dispatchEvent(new Event('input', { bubbles: true }))
  await act(async () => (container.querySelector('button[type="submit"]') as HTMLButtonElement).click())
}

test('network_default false: the box starts off, and a run asks for no network', async () => {
  const submitted = await form({ data_sources: ['shop'], task_types: ['query'], config: CONFIG, network_default: false })
  expect(box().checked).toBe(false)
  expect(box().disabled).toBe(false)
  await start()
  expect(submitted.at(-1)?.network).toBe(false)
})

test('network_default true: the box starts on', async () => {
  const submitted = await form({ data_sources: ['shop'], task_types: ['query'], config: CONFIG, network_default: true })
  expect(box().checked).toBe(true)
  await start()
  expect(submitted.at(-1)?.network).toBe(true)
})

test("the server's 409 detail is shown when the box is turned on against it", async () => {
  const detail = 'the settings turn the network off here (sandbox.network = false): runs have no network'
  await form({ data_sources: ['shop'], task_types: ['query'], config: CONFIG, network_default: false }, async () => Promise.reject(new Error(detail)))
  act(() => box().click())
  expect(box().checked).toBe(true)
  await start()
  expect(container.querySelector('[role="alert"]')?.textContent).toBe(detail)
})
