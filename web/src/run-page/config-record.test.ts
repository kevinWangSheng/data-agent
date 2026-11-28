// @vitest-environment jsdom
//
// Unit tests for ticket 149: the run page's Config block shows the run's `config` event (ticket
// 146): the hash, the config files merged, and the full config behind a toggle; a run without
// the event says "not recorded" and shows the rest of the block as before.

import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, test } from 'vitest'

import { buildRunView, type RunEvent } from '../run-view/model'
import { Side } from './Side'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const TS = '2026-11-15T09:00:00+00:00'
const TOML = '[model]\nname = "claude-opus-5-5"\napi_key = "${ANTHROPIC_API_KEY}"\n'
const SHA = '3f2a9c71be04d8e5' + 'c'.repeat(48)
const FILES = ['/home/u/.config/data-agent/config.toml', '/w/project/shop.toml']

const version: RunEvent = { seq: 0, type: 'version', ts: TS, config: 'shop', model: 'claude-opus-5-5' }
const configEvent: RunEvent = { seq: 1, type: 'config', ts: TS, config: TOML, sha256: SHA, files: FILES, file_hashes: {} }

function side(events: RunEvent[]) {
  return createElement(Side, {
    view: buildRunView(events),
    notes: {},
    trace: null,
    replaying: false,
    numbers: new Map(),
    onSelect: () => {},
    selected: null,
  })
}

/** The Config block's term → definition pairs, by text. */
function configRows(root: ParentNode): Map<string, string> {
  const block = [...root.querySelectorAll('.sec')].find((s) => s.querySelector('h2')?.textContent === 'Config')
  const terms = [...(block?.querySelectorAll('dt') ?? [])]
  return new Map(terms.map((dt) => [dt.textContent ?? '', dt.nextElementSibling?.textContent ?? '']))
}

function parse(markup: string): HTMLElement {
  const div = document.createElement('div')
  div.innerHTML = markup
  return div
}

describe('a run with a config event', () => {
  test('shows the short hash, the files in merge order, and keeps the config name', () => {
    const page = parse(renderToStaticMarkup(side([version, configEvent])))
    const rows = configRows(page)
    expect(rows.get('config')).toBe('shop')
    expect(rows.get('config hash')).toContain('3f2a9c71be04')
    expect(rows.get('config hash')).not.toContain(SHA)
    expect(page.querySelector(`[title="${SHA}"]`)).not.toBeNull()
    expect(rows.get('config files')).toBe('config.toml → shop.toml')
    for (const file of FILES) expect(page.querySelector(`[title="${file}"]`)).not.toBeNull()
  })

  test('the full config opens on a click, as TOML text', async () => {
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container)
    await act(async () => root.render(side([version, configEvent])))
    const details = container.querySelector<HTMLDetailsElement>('[data-testid="effective-config"]')
    expect(details?.open).toBe(false)
    act(() => details?.querySelector('summary')?.click())
    expect(details?.open).toBe(true)
    expect(details?.querySelector('pre')?.textContent).toBe(TOML)
    act(() => root.unmount())
    container.remove()
  })

  test('the full-config toggle shows a caret, and the copy button names the hash', () => {
    const page = parse(renderToStaticMarkup(side([version, configEvent])))
    const summary = page.querySelector('[data-testid="effective-config"] > summary')
    expect(summary?.querySelector('svg.caret')).not.toBeNull()
    expect(page.querySelector('button[aria-label="Copy hash"]')).not.toBeNull()
  })

  test('a run on the code defaults (no files) says so', () => {
    const page = parse(renderToStaticMarkup(side([version, { ...configEvent, files: [] }])))
    expect(configRows(page).get('config files')).toBe('none (code defaults)')
  })

  test('fields the event lacks read as not recorded, and nothing throws', () => {
    const page = parse(renderToStaticMarkup(side([version, { seq: 1, type: 'config', ts: TS }])))
    const rows = configRows(page)
    expect(rows.get('config hash')).toBe('not recorded')
    expect(rows.get('config files')).toBe('not recorded')
    expect(page.querySelector('[data-testid="effective-config"]')).toBeNull()
  })
})

describe('a run without a config event (an old run, a replay sample)', () => {
  test('marks the effective config not recorded and shows the rest as before', () => {
    const page = parse(renderToStaticMarkup(side([version])))
    const rows = configRows(page)
    expect(rows.get('config')).toBe('shop')
    expect(rows.get('model')).toBe('claude-opus-5-5')
    expect(rows.get('config hash')).toBe('not recorded')
    expect(rows.get('config files')).toBe('not recorded')
    expect(page.querySelector('[data-testid="effective-config"]')).toBeNull()
  })
})
