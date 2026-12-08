// The settings page (settings ticket 160; spec S1, S3, S7, S9): a layer's keys (organisation,
// workspace, channel, personal), each with where its value comes from; what the person may change
// here is editable, a key `[policy]` locks is greyed out, the deployment's keys and data sources
// are shown only. Where the config files and the stored org layer disagree it says so, and an
// organisation admin may take the files' values. Each layer's change history is below, then the
// deployment's Memory (./MemorySection.tsx).
//
// `<base>settings?scope=<scope id>` opens a layer (the link `!configure` gives opens a channel's).

import { Lock } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'

import type { AccountSource, Change, Layer, Me, SettingRow } from '../data/source'
import { errorText } from '../format'
import { MemorySection } from './MemorySection'
import { changeText, editText, grouped, parseValue, scopeLabel, shownValue, sourceLabel, tabsFor } from './model'

/** The page's address for a layer. */
export function settingsUrl(scope: string | null, base: string): string {
  return `${base}settings${scope ? `?scope=${encodeURIComponent(scope)}` : ''}`
}

/** Whether an address is the settings page's. */
export function isSettingsPath(pathname: string, base: string): boolean {
  return pathname === `${base}settings` || pathname === `${base}settings/`
}

/** The layer the address names, null for none (the organisation's). */
export function readScope(search: string): string | null {
  return new URLSearchParams(search).get('scope') || null
}

export function SettingsPage({ account, scope, onScope }: { account: AccountSource; scope: string | null; onScope: (scope: string) => void }) {
  const [me, setMe] = useState<Me | null>(null)
  const [layer, setLayer] = useState<Layer | null>(null)
  const [history, setHistory] = useState<Change[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const shown = scope ?? 'org'

  useEffect(() => {
    let gone = false
    account
      .me()
      .then((m) => !gone && setMe(m))
      .catch(() => {})
    return () => {
      gone = true
    }
  }, [account])

  // The layer on show now: an answer for another one (a save that came back after the person
  // switched layers) is dropped.
  const current = useRef(shown)
  current.current = shown

  useEffect(() => {
    let gone = false
    setLayer(null)
    setHistory(null)
    setError(null)
    account
      .settings(shown)
      .then((l) => !gone && setLayer(l))
      .catch((e: unknown) => !gone && setError(errorText(e)))
    account
      .history(shown)
      .then((h) => !gone && setHistory(h))
      .catch(() => !gone && setHistory([]))
    return () => {
      gone = true
    }
  }, [account, shown])

  // One change at a time: each answer is the whole layer, so an older one arriving last would
  // undo a newer change on the page.
  const [saving, setSaving] = useState(false)
  const pending = useRef(false)

  /** Makes a change (a refusal goes up to the caller); then the layer as the server answers it,
   *  and the history again. */
  const change = useCallback(
    async (call: () => Promise<Layer>) => {
      if (pending.current) return
      pending.current = true
      setSaving(true)
      try {
        const next = await call()
        if (next.scope !== current.current) return
        setLayer(next)
        account
          .history(next.scope)
          .then((h) => current.current === next.scope && setHistory(h))
          .catch(() => {})
      } finally {
        pending.current = false
        setSaving(false)
      }
    },
    [account],
  )

  const tabs = tabsFor(me, shown)
  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl p-4 flex flex-col gap-4" data-testid="settings-page">
        <div className="flex items-center gap-3 flex-wrap">
          <h1 className="text-[15px] font-semibold">Settings</h1>
          <nav className="seg" aria-label="Layers">
            {tabs.map((tab) => (
              <button type="button" key={tab.scope} className={tab.scope === shown ? 'on' : ''} aria-current={tab.scope === shown ? 'page' : undefined} onClick={() => onScope(tab.scope)} title={tab.scope}>
                {tab.label}
              </button>
            ))}
          </nav>
          <ScopeBox onScope={onScope} />
        </div>
        <p className="text-[12px] text-ink-3">
          A layer's value holds over the layers above it: organisation &lt; workspace &lt; channel (or your personal layer, in direct messages and runs from this site). Each run reads the settings when it starts.
        </p>
        {error && (
          <div className="banner banner-fail" role="alert">
            Could not load the settings of {scopeLabel(shown, me)}: {error}
          </div>
        )}
        {!layer && !error && <div className="text-ink-3">Loading {scopeLabel(shown, me)}…</div>}
        {layer && <LayerView account={account} layer={layer} me={me} saving={saving} onChange={change} />}
        {layer && <HistoryView history={history} />}
        {/* The deployment's, not the layer's (memory ticket 180); once the page knows who is in. */}
        {account.memory && me && <MemorySection memory={account.memory} admin={me.org_admin} />}
      </div>
    </div>
  )
}

/** Opens a layer by its scope id (another channel, say). */
function ScopeBox({ onScope }: { onScope: (scope: string) => void }) {
  const [text, setText] = useState('')
  const open = (e: FormEvent) => {
    e.preventDefault()
    if (text.trim()) onScope(text.trim())
  }
  return (
    <form className="flex items-center gap-1.5 ml-auto" onSubmit={open}>
      <input
        aria-label="Scope id"
        className="mono text-[11.5px] rounded-md border border-line-2 bg-panel-2 px-2 py-1 w-72"
        placeholder="channel:slack:T…:C…"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <button type="submit" className="btn btn-sm">
        Open
      </button>
    </form>
  )
}

/** Makes a change through the server, which answers with the layer. */
type OnChange = (call: () => Promise<Layer>) => Promise<void>

export function LayerView({ account, layer, me, saving, onChange }: { account: AccountSource; layer: Layer; me: Me | null; saving: boolean; onChange: OnChange }) {
  const { settings, deployment } = grouped(layer.keys)
  return (
    <>
      {layer.errors.map((e) => (
        <div key={e.key} className="banner banner-fail" role="alert" data-testid="settings-error">
          {e.detail}. Runs here are refused until <code className="mono">{e.key}</code> is changed.
        </div>
      ))}
      {layer.mismatches.length > 0 && <Mismatches account={account} layer={layer} admin={me?.org_admin ?? false} saving={saving} onChange={onChange} />}
      <section className="pane" aria-label="Settings">
        <h2 className="sec text-[13px] font-semibold px-3 pt-2.5">{scopeLabel(layer.scope, me)}</h2>
        <SettingsTable account={account} scope={layer.scope} rows={settings} saving={saving} onChange={onChange} />
      </section>
      <section className="pane" aria-label="Data sources">
        <h2 className="text-[13px] font-semibold px-3 pt-2.5">Data sources</h2>
        <table className="runs-tbl w-full text-[12px]" data-testid="settings-sources">
          <thead>
            <tr>
              <th>Name</th>
              <th>Kind</th>
              <th>Access</th>
              <th>Open here</th>
            </tr>
          </thead>
          <tbody>
            {layer.sources.map((s) => (
              <tr key={s.name}>
                <td className="mono">{s.name}</td>
                <td>{s.kind}</td>
                <td>{s.read_only ? 'read only' : 'read; dbt writes a schema of its own'}</td>
                <td>{s.open ? 'yes' : 'no'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="px-3 pb-2.5 pt-1 text-[11.5px] text-ink-3">
          The data sources are the deployment's (its config file). To add one, ask whoever runs this server; <code className="mono">chat.sources</code> above chooses which of them a layer opens.
        </p>
      </section>
      <section className="pane" aria-label="Deployment">
        <h2 className="text-[13px] font-semibold px-3 pt-2.5">Deployment</h2>
        <p className="px-3 text-[11.5px] text-ink-3">Set in the server's config files and environment; shown here, changed there.</p>
        <SettingsTable account={account} scope={layer.scope} rows={deployment} saving={saving} onChange={onChange} />
      </section>
    </>
  )
}

function Mismatches({ account, layer, admin, saving, onChange }: { account: AccountSource; layer: Layer; admin: boolean; saving: boolean; onChange: OnChange }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const take = async () => {
    setBusy(true)
    setError(null)
    try {
      await onChange(() => account.useFile(layer.scope, layer.mismatches.map((m) => m.key)))
    } catch (e: unknown) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="banner banner-block flex flex-col gap-1.5" data-testid="settings-mismatch">
      <div>The config files and the stored settings disagree; the stored values hold:</div>
      <ul className="list-disc pl-5 text-[12px]">
        {layer.mismatches.map((m) => (
          <li key={m.key}>
            <code className="mono">{m.key}</code>: file {shownValue(m.file)}, stored {shownValue(m.db)}
          </li>
        ))}
      </ul>
      {admin && (
        <div>
          <button type="button" className="btn btn-sm" onClick={() => void take()} disabled={saving}>
            {busy ? 'Taking…' : "Use the file's values"}
          </button>
        </div>
      )}
      {error && <div role="alert">{error}</div>}
    </div>
  )
}

function SettingsTable({ account, scope, rows, saving, onChange }: { account: AccountSource; scope: string; rows: SettingRow[]; saving: boolean; onChange: OnChange }) {
  return (
    <table className="runs-tbl w-full text-[12px]">
      <thead>
        <tr>
          <th className="w-[34%]">Key</th>
          <th>Value</th>
          <th className="w-[22%]">From</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <SettingLine key={row.key} account={account} scope={scope} row={row} saving={saving} onChange={onChange} />
        ))}
      </tbody>
    </table>
  )
}

export function SettingLine({ account, scope, row, saving, onChange }: { account: AccountSource; scope: string; row: SettingRow; saving: boolean; onChange: OnChange }) {
  const [text, setText] = useState(editText(row.value))
  const [error, setError] = useState<string | null>(null)

  // By the text, not the value: each answer of the server is new JSON (a list a new array), and an
  // edit not yet saved stays unless the value itself changed.
  const valueText = editText(row.value)
  useEffect(() => setText(valueText), [valueText])

  const save = async (value: unknown) => {
    setError(null)
    try {
      await onChange(() => account.writeSetting(scope, row.key, value))
    } catch (e: unknown) {
      setError(errorText(e))
    }
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    let value: unknown
    try {
      value = parseValue(row.type, text, row.value)
    } catch (err: unknown) {
      setError(`${row.key}: ${errorText(err)}`)
      return
    }
    void save(value)
  }

  const readOnly = !row.editable
  // A value this layer stores may be taken away, a locked key's too (one the policy came to
  // refuse after it was stored).
  const reset = row.resettable && (
    <button type="button" className="btn btn-sm" disabled={saving} onClick={() => void save(null)} aria-label={`Reset ${row.key}`} title="Take this layer's value away; the layer above holds again">
      Reset
    </button>
  )
  const why = row.locked ? 'Locked by [policy]' : row.kind === 'deployment' ? 'A deployment key: set in the config files' : 'You may not change this here'
  return (
    <tr data-testid={`setting-${row.key}`} data-editable={row.editable} data-locked={row.locked} className={row.locked ? 'opacity-50' : undefined}>
      <td className="mono align-top">
        {row.key}
        {row.kind === 'behavior' && <span className="tag ml-1.5">behaviour</span>}
      </td>
      <td className="align-top">
        {readOnly ? (
          <span className="flex items-center gap-1.5">
            <span className="mono">
              {row.locked && <Lock className="inline h-3 w-3 mr-1" role="img" aria-label="locked" />}
              {shownValue(row.value)}
            </span>
            {/* Read by a screen reader once; a `title` too would be read twice. */}
            <span className="sr-only">{why}</span>
            {reset}
          </span>
        ) : (
          <form className="flex items-center gap-1.5" onSubmit={submit}>
            <Editor row={row} text={text} onText={setText} />
            <button type="submit" className="btn btn-sm" disabled={saving} aria-label={`Save ${row.key}`}>
              Save
            </button>
            {reset}
          </form>
        )}
        {error && (
          <div className="text-[11.5px] text-fail mt-1" role="alert">
            {error}
          </div>
        )}
      </td>
      <td className="align-top text-ink-3" data-testid="setting-source">
        {sourceLabel(row)}
      </td>
    </tr>
  )
}

function Editor({ row, text, onText }: { row: SettingRow; text: string; onText: (text: string) => void }) {
  const label = `${row.key} value`
  const box = 'mono text-[12px] rounded-md border border-line-2 bg-panel-2 px-2 py-0.5 flex-1 min-w-0'
  if (row.type === 'bool' || row.choices.length > 0) {
    const choices = row.type === 'bool' ? ['true', 'false'] : row.choices
    return (
      <select aria-label={label} className={box} value={text} onChange={(e) => onText(e.target.value)}>
        <option value="">(not set)</option>
        {choices.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    )
  }
  if (row.type?.startsWith('list[')) {
    // One item a line (`parseValue`): an item may hold a comma. Between 2 and 8 lines tall; a longer
    // list scrolls.
    return <textarea aria-label={label} className={box} rows={Math.min(8, Math.max(2, text.split('\n').length))} value={text} onChange={(e) => onText(e.target.value)} placeholder="one per line" />
  }
  if (row.key === 'instructions.text') {
    return <textarea aria-label={label} className={`${box} min-h-[52px]`} value={text} onChange={(e) => onText(e.target.value)} />
  }
  return <input aria-label={label} className={box} value={text} onChange={(e) => onText(e.target.value)} />
}

/** A change's time in UTC, to the second, saying so (the server's carries its offset). */
function utcText(at: string): string {
  const time = new Date(at)
  return Number.isNaN(time.getTime()) ? at : `${time.toISOString().replace('T', ' ').slice(0, 19)} UTC`
}

export function HistoryView({ history }: { history: Change[] | null }) {
  return (
    <section className="pane" aria-label="History">
      <h2 className="text-[13px] font-semibold px-3 pt-2.5">History</h2>
      {history === null ? (
        <div className="px-3 pb-2.5 text-ink-3">Loading…</div>
      ) : history.length === 0 ? (
        <div className="px-3 pb-2.5 text-ink-3 text-[12px]">No change to this layer yet.</div>
      ) : (
        <table className="runs-tbl w-full text-[12px]" data-testid="settings-history">
          <thead>
            <tr>
              <th>When</th>
              <th>Who</th>
              <th>Key</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {[...history].reverse().map((c, i) => (
              <tr key={`${c.at}-${i}`}>
                <td className="mono whitespace-nowrap">{utcText(c.at)}</td>
                <td className="mono">{c.user}</td>
                <td className="mono">{c.key}</td>
                <td className="mono">{changeText(c)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
