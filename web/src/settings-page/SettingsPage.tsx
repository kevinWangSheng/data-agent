// The settings page (settings ticket 160; spec S1, S3, S7, S9): a layer's keys (organisation,
// workspace, channel, personal), each with where its value comes from; what the person may change
// here is editable, a key `[policy]` locks is greyed out, the deployment's keys and data sources
// are shown only. Where the config files and the stored org layer disagree it says so, and an
// organisation admin may take the files' values. Each layer's change history is below.
//
// `<base>settings?scope=<scope id>` opens a layer (the link `!configure` gives opens a channel's).

import { Lock } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'

import type { AccountSource, Change, Layer, Me, SettingRow } from '../data/source'
import { errorText } from '../format'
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

  /** A change made: the layer as the server answers it, and the history again. */
  const changed = useCallback(
    (next: Layer) => {
      if (next.scope !== current.current) return
      setLayer(next)
      account
        .history(next.scope)
        .then((h) => current.current === next.scope && setHistory(h))
        .catch(() => {})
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
        {layer && <LayerView account={account} layer={layer} me={me} onChanged={changed} />}
        {layer && <HistoryView history={history} />}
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

export function LayerView({ account, layer, me, onChanged }: { account: AccountSource; layer: Layer; me: Me | null; onChanged: (layer: Layer) => void }) {
  const { settings, deployment } = grouped(layer.keys)
  return (
    <>
      {layer.errors.map((e) => (
        <div key={e.key} className="banner banner-fail" role="alert" data-testid="settings-error">
          {e.detail}. Runs here are refused until <code className="mono">{e.key}</code> is changed.
        </div>
      ))}
      {layer.mismatches.length > 0 && <Mismatches account={account} layer={layer} admin={me?.org_admin ?? false} onChanged={onChanged} />}
      <section className="pane" aria-label="Settings">
        <h2 className="sec text-[13px] font-semibold px-3 pt-2.5">{scopeLabel(layer.scope, me)}</h2>
        <SettingsTable account={account} scope={layer.scope} rows={settings} onChanged={onChanged} />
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
        <SettingsTable account={account} scope={layer.scope} rows={deployment} onChanged={onChanged} />
      </section>
    </>
  )
}

function Mismatches({ account, layer, admin, onChanged }: { account: AccountSource; layer: Layer; admin: boolean; onChanged: (layer: Layer) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const take = async () => {
    setBusy(true)
    setError(null)
    try {
      onChanged(await account.useFile(layer.scope, layer.mismatches.map((m) => m.key)))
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
          <button type="button" className="btn btn-sm" onClick={() => void take()} disabled={busy}>
            {busy ? 'Taking…' : "Use the file's values"}
          </button>
        </div>
      )}
      {error && <div role="alert">{error}</div>}
    </div>
  )
}

function SettingsTable({ account, scope, rows, onChanged }: { account: AccountSource; scope: string; rows: SettingRow[]; onChanged: (layer: Layer) => void }) {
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
          <SettingLine key={row.key} account={account} scope={scope} row={row} onChanged={onChanged} />
        ))}
      </tbody>
    </table>
  )
}

export function SettingLine({ account, scope, row, onChanged }: { account: AccountSource; scope: string; row: SettingRow; onChanged: (layer: Layer) => void }) {
  const [text, setText] = useState(editText(row.value))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // By the text, not the value: each answer of the server is new JSON (a list a new array), and an
  // edit not yet saved stays unless the value itself changed.
  const valueText = editText(row.value)
  useEffect(() => setText(valueText), [valueText])

  const save = async (value: unknown) => {
    setBusy(true)
    setError(null)
    try {
      onChanged(await account.writeSetting(scope, row.key, value))
    } catch (e: unknown) {
      setError(errorText(e))
    } finally {
      setBusy(false)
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
    <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void save(null)} aria-label={`Reset ${row.key}`} title="Take this layer's value away; the layer above holds again">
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
            <span className="mono" title={why}>
              {row.locked && <Lock className="inline h-3 w-3 mr-1" role="img" aria-label="locked" />}
              {shownValue(row.value)}
            </span>
            <span className="sr-only">{why}</span>
            {reset}
          </span>
        ) : (
          <form className="flex items-center gap-1.5" onSubmit={submit}>
            <Editor row={row} text={text} onText={setText} />
            <button type="submit" className="btn btn-sm" disabled={busy} aria-label={`Save ${row.key}`}>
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
  if (row.key === 'instructions.text') {
    return <textarea aria-label={label} className={`${box} min-h-[52px]`} value={text} onChange={(e) => onText(e.target.value)} />
  }
  return <input aria-label={label} className={box} value={text} onChange={(e) => onText(e.target.value)} placeholder={row.type?.startsWith('list[') ? 'a, b, c' : undefined} />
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
