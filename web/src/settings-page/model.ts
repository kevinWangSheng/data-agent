// What the settings page shows of a layer (settings ticket 160; spec S1, S3, S7, S9): the
// layers a person may open, where each value comes from, and how an edited value is read back.
// The server decides what may be changed (`editable`); the page only shows it.

import type { Change, Me, SettingRow } from '../data/source'

/** A layer the page offers, by its scope id (contract 3 of settings ticket 157). */
export type Tab = { scope: string; label: string }

const KIND_LABELS: Record<string, string> = { org: 'Organisation', workspace: 'Workspace', channel: 'Channel', user: 'Personal' }

/** What a scope id is called on the page: `Channel C0SALES01`, `Personal`, `Organisation`. */
export function scopeLabel(scope: string, me?: Me | null): string {
  const parts = scope.split(':')
  const kind = KIND_LABELS[parts[0]] ?? scope
  if (parts[0] === 'org') return kind
  if (parts[0] === 'user') return me?.user && scope === `user:${me.user}` ? 'Personal (you)' : `Personal ${parts.slice(1).join(':')}`
  return `${kind} ${parts.at(-1) ?? ''}`.trim()
}

/** The layers a person is offered: the organisation, the workspace they signed in from, their own
 *  layer, and the scope the address names (a channel from `!configure`) where it is none of them. */
export function tabsFor(me: Me | null, asked: string | null): Tab[] {
  const scopes = ['org']
  if (me?.workspace) scopes.push(me.workspace)
  if (asked && asked.startsWith('channel:')) scopes.push(asked)
  if (me?.user) scopes.push(`user:${me.user}`)
  if (asked && !scopes.includes(asked)) scopes.push(asked)
  return scopes.map((scope) => ({ scope, label: scopeLabel(scope, me) }))
}

/** Where a value comes from, in words (spec S7: code default / file / which database layer /
 *  locked). */
export function sourceLabel(row: Pick<SettingRow, 'source' | 'locked'>): string {
  if (row.locked) return 'locked by [policy]'
  const source = row.source
  if (source === null) return 'not set'
  if (source === 'default') return 'code default'
  if (source === 'file') return 'config file'
  if (source === 'policy') return 'held by [policy]'
  if (source === 'cli') return 'command line'
  if (source.startsWith('env:')) return `environment ${source.slice(4)}`
  if (KIND_LABELS[source]) return `database: ${KIND_LABELS[source].toLowerCase()} layer`
  return source
}

/** A value as one line of text: lists joined by commas, unset as an em dash. */
export function shownValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (Array.isArray(value)) return value.length === 0 ? '(none)' : value.map(String).join(', ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

/** What the editor's text means for a key of `type`; an Error naming the problem when it is no
 *  such value (the server checks again). An empty text is no value (null), except for a list
 *  that is one now (`shown`): it stays an empty list, which opens nothing (`chat.sources`), not
 *  everything; taking a value away is Reset's. A list's text is empty only when it has no
 *  characters at all: blank lines are items. */
export function parseValue(type: string | null, text: string, shown: unknown = null): unknown {
  if (type?.startsWith('list[')) {
    if (text === '') return Array.isArray(shown) ? [] : null
    // One item a line, each as written (an MCP server's argument may hold a comma, a space, or
    // nothing); a newline at the end ends the last item.
    const lines = text.split('\n').map((line) => line.replace(/\r$/, ''))
    return lines.at(-1) === '' ? lines.slice(0, -1) : lines
  }
  const trimmed = text.trim()
  if (type === 'bool') {
    if (trimmed === 'true') return true
    if (trimmed === 'false') return false
    if (trimmed === '') return null
    throw new Error('true or false')
  }
  if (trimmed === '') return null
  if (type === 'int' || type === 'number') {
    const n = Number(trimmed)
    if (!Number.isFinite(n) || (type === 'int' && !Number.isInteger(n))) throw new Error(type === 'int' ? 'a whole number' : 'a number')
    return n
  }
  return text
}

/** The editor's text for a value: the inverse of `parseValue`. A list whose last item is empty
 *  gets a newline after it, which `parseValue` takes as the end of that item, so `['a', '']` and
 *  `['']` come back as they went (not `['a']` and `[]`). */
export function editText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) {
    const text = value.map(String).join('\n')
    return value.length > 0 && String(value.at(-1)) === '' ? `${text}\n` : text
  }
  return String(value)
}

/** A change in one line: `before → after`, a secret's as changed only (S9). */
export function changeText(change: Change): string {
  if (change.secret) return 'changed'
  return `${shownValue(change.before)} → ${shownValue(change.after)}`
}

/** The keys split in two, each in the server's order: the settings keys, and the deployment's. */
export function grouped(rows: SettingRow[]): { settings: SettingRow[]; deployment: SettingRow[] } {
  return {
    settings: rows.filter((row) => row.kind !== 'deployment'),
    deployment: rows.filter((row) => row.kind === 'deployment'),
  }
}
