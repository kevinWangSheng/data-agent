// The data source the pages read through (.scratch/web-ui/spec.md, "一套前端，两个数据来源"). The
// build picks one (`VITE_DATA_SOURCE`, src/App.tsx):
//
// - static (the published site): the export command's layout: per run `runs/<id>/events.jsonl`
//   and `runs/<id>/meta.json`, and the evaluation page's `eval.json`; plus `home.json`, which the
//   site build makes from the export for the first screen (./home.ts), which also lists the
//   recorded conversations, each turn of them a run in `runs/<id>/`. The export's `index.json`
//   is not read: it holds every dev trial, and the online history list shows only the featured
//   runs (spec "历史列表"). Read only.
// - local (`data-agent web`): the backend's API (src/data_agent/web/app.py). It also offers the
//   live operations: the run list with each run's status, the form's options, submit, cancel,
//   following a running run over SSE, and the conversations (the chat routes whose contract is
//   tests/acceptance/test_chat_api.py's docstring). And the account (`account`, settings ticket
//   160): who is signed in, the ways in, and the settings page's layers (contract 6 of settings
//   ticket 157, tests/acceptance/test_settings_api.py's docstring). A 401 from any `/api` call
//   (a cloud server without a session) is told to the `onUnauthorized` listeners, so the app
//   shows its sign-in page; local mode never answers 401.

import type { IndexTurn, TurnRun } from '../chat-view/model'
import { buildRunView, type RunEvent, type RunNotes, type RunStatus, type TaskType } from '../run-view/model'
import type { Evaluation } from './evaluation'
import type { Home, RecordedConversation } from './home'

export type RunData = { notes: RunNotes; events: RunEvent[] }

/** A run's row in the history list: the backend's run list (`GET /api/runs`) locally, `rowOf`
 *  online. */
export type RunRow = {
  id: string
  task: string | null
  task_type: TaskType | null
  config: string | null
  status: RunStatus
  /** The first event's `ts`. */
  started_at: string | null
  duration_ms: number | null
  cost_usd: number | null
}

/** The server's config every web run gets (`GET /api/options` `config`): the form shows it and
 *  picks none (product-config ticket 144). Names and numbers only. */
export type ConfigSummary = {
  name: string
  layers: { skill: boolean; verifiers: boolean; context: boolean }
  model: string | null
  effort: string | null
  max_budget_usd: number | null
  max_turns: { query: number | null; dbt: number | null; large: number | null }
  agent_timeout_sec: number | null
  /** The server's network switch: off, no run may have the network. */
  network: boolean
}

/** What the run form offers (`GET /api/options`): the data sources the person's settings open,
 *  by name only, the config, and `network_default`, the network a run gets when it does not ask
 *  (the effective `sandbox.network` where the person is; settings ticket 160). */
export type RunOptions = { data_sources: string[]; task_types: TaskType[]; config: ConfigSummary; network_default: boolean }

/** Who is signed in (`GET /api/me`): `user` null for the admin token and local mode. */
export type Me = { user: string | null; workspace: string | null; org_admin: boolean }

/** How this server lets people in (`GET /auth/methods`). */
export type SignInMethods = { slack: boolean; token: boolean }

/** A key's kind (spec S1, S7): who may change it, or nobody here (`deployment`). */
export type KeyKind = 'access' | 'behavior' | 'deployment'

/** A key of a layer (`GET /api/settings`). `value` as written (a `${VAR}` reference kept);
 *  `source` `default`, `file`, `org`, `workspace`, `channel`, `user`, `policy`, `env:<VAR>` or
 *  `cli`, null when no layer sets it; `type` and `choices` for the editor. */
export type SettingRow = {
  key: string
  value: unknown
  source: string | null
  locked: boolean
  editable: boolean
  /** The layer stores a value of its own the person may take away (a locked key's too). */
  resettable: boolean
  kind: KeyKind
  type: string | null
  choices: string[]
}

/** A deployment's data source as the settings page shows it: never its connection. */
export type SettingsSource = { name: string; kind: string; read_only: boolean; open: boolean }

/** A key the config files and the stored org layer give different values. */
export type Mismatch = { key: string; file: unknown; db: unknown }

/** A layer as the settings page shows it. `errors`: stored values the policy refuses, left out
 *  until they are changed. */
export type Layer = {
  scope: string
  keys: SettingRow[]
  sources: SettingsSource[]
  mismatches: Mismatch[]
  errors: { key: string; detail: string }[]
}

/** A change of a layer (`GET /api/settings/history`); a secret's has `secret` and no value. */
export type Change = { user: string; at: string; scope: string; key: string; before: unknown; after: unknown; secret: boolean }

/** Who did something to a memory, as recorded: a platform user id, or `local` for local mode and
 *  the admin token (memory decision M14). */
export type Actor = string

/** An active memory (`GET /api/memory`). An ordinary person gets `id`, `source`, `kind` and `text`
 *  only (M22); an org admin the whole row. */
export type MemoryRow = {
  id: number
  source: string
  kind: string
  text: string
  status?: string
  replaces?: number | null
  proposal_id?: number | null
  created_by?: Actor
  created_at?: string
  ended_by?: Actor | null
  ended_at?: string | null
}

/** A proposal as stored (`GET /api/memory/proposals`, pending ones only). `previously`: the same
 *  text was declined or deleted before (M13). `started_by` is who started the run, `senders` who
 *  sent the messages it cites (M14). */
export type Proposal = {
  id: number
  run_id: string
  tool_use_id: string | null
  source: string | null
  kind: string | null
  text: string | null
  evidence_refs: string[]
  /** Each cited `query_N`'s data source. */
  queries: Record<string, string>
  replaces: number | null
  status: string
  reason: string | null
  previously: 'declined' | 'deleted' | null
  started_by: Actor
  senders: Actor[]
  created_at: string
  decided_by: Actor | null
  decided_at: string | null
}

/** What one of a proposal's evidence refs is in its run's events: a message, a query (its SQL,
 *  data source and the start of its result), or nothing the events hold (`kind` null). */
export type Evidence =
  | { ref: string; kind: 'message'; text: string | null; sender: Actor | null }
  | { ref: string; kind: 'query'; sql: string | null; source: string | null; result: string }
  | { ref: string; kind: null }

/** A run's candidate and what became of it (`GET /api/runs/{id}/memory`, M9): stored (`pending`,
 *  `duplicate`, `rejected` with its reason, or decided since), or `unsaved` (`id` null: the run
 *  did not end well, or its candidates are not stored yet). */
export type RunProposal = {
  id: number | null
  run_id: string
  source: string | null
  kind: string | null
  text: string | null
  status: string
  reason: string | null
}

/** Memory: the active memories (anyone), and the review of proposals (org admins only; the
 *  server answers 403 to anyone else). A refusal fails with the server's reason (409 a conflict). */
export interface MemorySource {
  memories(): Promise<MemoryRow[]>
  proposals(): Promise<Proposal[]>
  evidence(id: number): Promise<Evidence[]>
  /** Makes the proposal an active memory; answers it. */
  approve(id: number): Promise<MemoryRow>
  decline(id: number): Promise<Proposal>
  /** A new memory of `text` replacing this one (M12); answers the new one. */
  edit(id: number, text: string): Promise<MemoryRow>
  remove(id: number): Promise<void>
}

/** The signed-in person and the settings (local and cloud servers). */
export interface AccountSource {
  me(): Promise<Me>
  methods(): Promise<SignInMethods>
  /** Where Sign in with Slack starts (the server redirects to Slack and back to `/`). */
  slackSignInUrl: string
  /** Signs in with the admin token; fails with the server's reason. */
  signInWithToken(token: string): Promise<void>
  /** Called on each 401 of an `/api` call; returns a function that stops it. */
  onUnauthorized(listener: () => void): () => void
  /** A layer; fails with the server's reason (403 for a layer the person may not see). */
  settings(scope: string): Promise<Layer>
  /** Changes a key of a layer (`null` takes the layer's value away); answers the layer. */
  writeSetting(scope: string, key: string, value: unknown): Promise<Layer>
  history(scope: string): Promise<Change[]>
  /** Takes the config files' values of `keys` into the layer; answers the layer. */
  useFile(scope: string, keys: string[]): Promise<Layer>
  /** The live server's account always has it; optional so stand-ins without memory need not. */
  memory?: MemorySource
}

/** A 401 of an `/api` call: no session, or one that ended. */
export class Unauthorized extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'Unauthorized'
  }
}

export type Submission = { task: string; task_type: TaskType; data_source: string; network?: boolean }

/** A turn of a conversation row: the index's turn plus its run's status as `/api/runs` gives it. */
export type ConversationTurn = IndexTurn & { status: RunStatus }

/** A row of `GET /api/conversations`: a conversation, or a run started on its own (`single_run`,
 *  one turn, no follow-up). `running` holds from a turn's start until its process exited. */
export type ConversationRow = {
  id: string
  single_run: boolean
  created_at: string | null
  running: boolean
  turns: ConversationTurn[]
}

/** What a message did: started a turn (the conversation was idle) or went into the running one. */
export type Sent = { kind: 'turn'; turn: number; run_id: string } | { kind: 'steer'; run_id: string; id: string }

/** What `follow` hands over: new events in order, and the notes once the backend says the run ended. */
export type FollowHandlers = { events(batch: RunEvent[]): void; notes(notes: RunNotes): void }

export interface LiveSource {
  options(): Promise<RunOptions>
  /** Starts a run; answers its id. Fails with the backend's reason when refused. */
  submit(submission: Submission): Promise<string>
  /** Stops a run this server started; answers its row as it ended. */
  cancel(id: string): Promise<RunRow>
  /** Streams the run's events after `after` (a `seq`) until the run ends; returns a stop function. */
  follow(id: string, after: number, on: FollowHandlers): () => void
  /** A run's events so far. */
  events(id: string): Promise<RunEvent[]>
  /** Every conversation and single run, newest first. */
  conversations(): Promise<ConversationRow[]>
  conversation(id: string): Promise<ConversationRow>
  /** Starts an empty conversation; answers its id. */
  startConversation(): Promise<string>
  /** Sends a user message: a new turn when the conversation is idle, else into the running turn. */
  send(id: string, text: string, network?: boolean): Promise<Sent>
  /** Stops the conversation's running turn; answers its row. */
  cancelTurn(id: string): Promise<ConversationRow>
  /** The run's memory candidates, each with its status (M9). */
  runMemory?(runId: string): Promise<RunProposal[]>
}

export interface DataSource {
  /** The notes of every run the source offers, in its order. */
  listRuns(): Promise<RunNotes[]>
  loadRun(id: string): Promise<RunData>
  /** The history list's rows (spec "历史列表"), newest start first: every run locally, the
   *  featured runs online. */
  history(): Promise<RunRow[]>
  /** Only the local backend has these. */
  live?: LiveSource
  account?: AccountSource
}

/** A recorded conversation with each turn's run, as the online site replays it. */
export type Recording = { conversation: RecordedConversation; runs: Record<string, TurnRun> }

/** What only the online site has: the first screen's summary, the evaluation page's data and the
 *  recorded conversations. */
export interface SiteSource {
  home(): Promise<Home>
  /** null when the data has no `eval.json` (the development fixtures). */
  evaluation(): Promise<Evaluation | null>
  /** A recorded conversation of `home.json` and its turns' runs; fails for an id it does not list. */
  recording(id: string): Promise<Recording>
}

export function parseEventLines(text: string): RunEvent[] {
  return text
    .split('\n')
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as RunEvent)
}

/** Reads the static files under `root` (a URL path ending in `/`). */
export function staticSource(root: string, fetchFn: typeof fetch = fetch): DataSource & SiteSource {
  const get = async (path: string) => {
    const response = await fetchFn(`${root}${path}`)
    if (!response.ok) throw new Error(`${root}${path}: ${response.status} ${response.statusText}`)
    return response
  }
  let home: Promise<Home> | null = null
  // Read once for the run list and the scores; a failed read is tried again next time.
  const readHome = () =>
    (home ??= get('home.json')
      .then((r) => r.json() as Promise<Home>)
      .catch((e: unknown) => {
        home = null
        throw e
      }))
  const loadRun = async (id: string): Promise<RunData> => {
    const dir = `runs/${encodeURIComponent(id)}/`
    const [notes, events] = await Promise.all([
      get(`${dir}meta.json`).then((r) => r.json() as Promise<RunNotes>),
      get(`${dir}events.jsonl`).then(async (r) => parseEventLines(await r.text())),
    ])
    return { notes, events }
  }
  const featured = async () => (await readHome()).runs.flatMap((r) => (r.id ? [r.id] : []))
  return {
    async listRuns() {
      return (await readHome()).runs
    },
    // The files hold no row, so each featured run is read for its own; there are three.
    history: async () => newestFirst(await Promise.all((await featured()).map(async (id) => rowOf(id, await loadRun(id))))),
    home: readHome,
    async evaluation() {
      const response = await fetchFn(`${root}eval.json`)
      if (response.status === 404) return null
      if (!response.ok) throw new Error(`${root}eval.json: ${response.status} ${response.statusText}`)
      return (await response.json()) as Evaluation
    },
    async recording(id) {
      const conversation = (await readHome()).conversations?.find((c) => c.id === id)
      if (!conversation) throw new Error(`no recorded conversation ${id}`)
      const runs = await Promise.all(conversation.turns.map(async (t) => [t.run_id, await loadRun(t.run_id)] as const))
      return { conversation, runs: Object.fromEntries(runs) }
    },
    loadRun,
  }
}

/** A run's history row as the run view model reads it, like the backend's row for a local run. */
export function rowOf(id: string, run: RunData): RunRow {
  const { summary } = buildRunView(run.events, run.notes)
  const started = run.events[0]?.ts ?? null
  return {
    id,
    task: summary.task,
    task_type: summary.taskType,
    config: summary.config,
    status: summary.status,
    started_at: started,
    duration_ms: started === null ? null : summary.durationMs,
    cost_usd: summary.costUsd,
  }
}

/** The run notes the backend's row gives: a run that ended without a `result` event was cancelled
 *  (by this server) or failed (its process exited); the run view model reads the rest from events. */
export function notesOf(row: RunRow): RunNotes {
  return { id: row.id, task: row.task, task_type: row.task_type, cancelled: row.status === 'cancelled', failed: row.status === 'failure' }
}

/** The run notes of a conversation turn, from its status in the row (as `notesOf` does for a run). */
export function turnNotes(turn: Pick<ConversationTurn, 'run_id' | 'message' | 'status'>): RunNotes {
  return { id: turn.run_id, task: turn.message, cancelled: turn.status === 'cancelled', failed: turn.status === 'failure' }
}

/** Whether the run may still write events: no `result` event yet, and the backend has not said it ended. */
export function isLive(run: RunData): boolean {
  return !run.notes.cancelled && !run.notes.failed && !run.events.some((e) => e.type === 'result')
}

export function newestFirst(rows: readonly RunRow[]): RunRow[] {
  const at = (row: RunRow) => (row.started_at === null ? Number.NEGATIVE_INFINITY : Date.parse(row.started_at) || Number.NEGATIVE_INFINITY)
  return [...rows].sort((a, b) => at(b) - at(a))
}

/** The part of `EventSource` that `follow` uses, so tests can stand in for it. */
export interface EventStream {
  onmessage: ((message: { data: string }) => void) | null
  onerror: (() => void) | null
  /** 0 connecting, 1 open, 2 closed (the browser gave up and will not reconnect). */
  readonly readyState: number
  close(): void
}

function browserStream(url: string): EventStream {
  const source = new EventSource(url)
  const stream: EventStream = {
    onmessage: null,
    onerror: null,
    get readyState() {
      return source.readyState
    },
    close: () => source.close(),
  }
  source.onmessage = (message) => stream.onmessage?.(message)
  source.onerror = () => stream.onerror?.()
  return stream
}

/** How long new events wait to be handed over together, so a burst renders once. */
const BATCH_MS = 100
/** `readyState` once the browser gave up on a stream and will not reconnect. */
const CLOSED = 2
/** How long to wait before opening a stream the browser gave up on. */
const REOPEN_MS = 2000

/** Reads the backend's API under `root` (a URL path ending in `/`, e.g. `/api/`); the sign-in
 *  routes are under `authRoot` (`/auth/` beside `/api/`). */
export function localSource(
  root: string,
  fetchFn: typeof fetch = fetch,
  openStream: (url: string) => EventStream = browserStream,
  authRoot: string = root.replace(/api\/$/, 'auth/'),
): DataSource {
  const unauthorized = new Set<() => void>()
  const send = async <T,>(path: string, init?: RequestInit): Promise<T> => {
    const response = await fetchFn(`${root}${path}`, init)
    if (response.status === 401) {
      const error = new Unauthorized(await reason(response))
      unauthorized.forEach((listener) => listener())
      throw error
    }
    if (!response.ok) throw new Error(await reason(response))
    // A 204 (a memory's delete) has no body.
    if (response.status === 204) return undefined as T
    return (await response.json()) as T
  }
  const put = <T,>(path: string, body: unknown) =>
    send<T>(path, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  /** A sign-in route: its 401 (a wrong token) is the form's to show, not a signed-out session. */
  const auth = async (path: string, init?: RequestInit): Promise<Response> => {
    const response = await fetchFn(`${authRoot}${path}`, init)
    if (!response.ok) throw new Error(await reason(response))
    return response
  }
  const scoped = (path: string, scope: string) => `${path}?scope=${encodeURIComponent(scope)}`
  const post = <T,>(path: string, body?: unknown) =>
    send<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  const rows = () => send<RunRow[]>('runs')
  const runPath = (id: string) => `runs/${encodeURIComponent(id)}`
  const conversationPath = (id: string) => `conversations/${encodeURIComponent(id)}`
  const proposalPath = (id: number) => `memory/proposals/${encodeURIComponent(id)}`

  const follow = (id: string, after: number, on: FollowHandlers) => {
    let last = after
    let stopped = false
    let buffer: RunEvent[] = []
    let batchTimer: ReturnType<typeof setTimeout> | undefined
    let reopenTimer: ReturnType<typeof setTimeout> | undefined
    let stream: EventStream

    const flush = () => {
      clearTimeout(batchTimer)
      batchTimer = undefined
      if (stopped || buffer.length === 0) return
      const batch = buffer
      buffer = []
      on.events(batch)
    }
    const end = () => {
      flush()
      stopped = true
      stream.close()
      clearTimeout(reopenTimer)
    }
    /** Takes an event not seen yet; a `result` event, the run's last, ends the follow. */
    const take = (event: RunEvent) => {
      // A frame sent again after a reconnect.
      if (stopped || event.seq <= last) return
      last = event.seq
      buffer.push(event)
      if (event.type === 'result') return end()
      batchTimer ??= setTimeout(flush, BATCH_MS)
    }
    /** After the stream fails. The server closes it once the run ended; a run that ended is told
     *  apart by its row, and the events it wrote after the last one seen (while the connection
     *  was down, say) are read before the follow ends. A run no longer listed is not followed.
     *  Otherwise the connection dropped: the browser reconnects with Last-Event-ID, or, when it
     *  gave up, the stream is opened again here. */
    const recover = async (failed: EventStream) => {
      try {
        const row = (await rows()).find((r) => r.id === id)
        if (stopped) return
        if (row === undefined) return end()
        if (row.status !== 'running') {
          const { events } = await send<{ events: RunEvent[] }>(`${runPath(id)}/events?after=${last}`)
          if (stopped) return
          events.forEach(take)
          end()
          on.notes(notesOf(row))
          return
        }
      } catch {
        // The backend is unreachable for now; try again below.
      }
      if (!stopped && failed === stream && failed.readyState === CLOSED) {
        reopenTimer = setTimeout(() => {
          if (!stopped) open()
        }, REOPEN_MS)
      }
    }
    const open = () => {
      const opened = openStream(`${root}${runPath(id)}/events?after=${last}`)
      stream = opened
      opened.onmessage = (message) => take(JSON.parse(message.data) as RunEvent)
      opened.onerror = () => {
        if (!stopped) void recover(opened)
      }
    }
    open()
    return () => {
      stopped = true
      buffer = []
      clearTimeout(batchTimer)
      clearTimeout(reopenTimer)
      stream.close()
    }
  }

  return {
    async listRuns() {
      return (await rows()).map(notesOf)
    },
    async loadRun(id) {
      const [{ events }, all] = await Promise.all([send<{ events: RunEvent[] }>(`${runPath(id)}/events`), rows()])
      const row = all.find((r) => r.id === id)
      return { events, notes: row ? notesOf(row) : { id } }
    },
    history: async () => newestFirst(await rows()),
    live: {
      options: () => send<RunOptions>('options'),
      submit: async (submission) => (await post<{ id: string }>('runs', submission)).id,
      cancel: (id) => post<RunRow>(`${runPath(id)}/cancel`),
      follow,
      events: async (id) => (await send<{ events: RunEvent[] }>(`${runPath(id)}/events`)).events,
      conversations: () => send<ConversationRow[]>('conversations'),
      conversation: (id) => send<ConversationRow>(conversationPath(id)),
      startConversation: async () => (await post<{ id: string }>('conversations', {})).id,
      send: (id, text, network) => post<Sent>(`${conversationPath(id)}/messages`, network === undefined ? { text } : { text, network }),
      cancelTurn: (id) => post<ConversationRow>(`${conversationPath(id)}/cancel`),
      runMemory: async (runId) => (await send<{ proposals: RunProposal[] }>(`${runPath(runId)}/memory`)).proposals,
    },
    account: {
      me: () => send<Me>('me'),
      methods: async () => (await (await auth('methods')).json()) as SignInMethods,
      slackSignInUrl: `${authRoot}slack/login`,
      signInWithToken: async (token) => {
        await auth('token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }) })
      },
      onUnauthorized: (listener) => {
        unauthorized.add(listener)
        return () => {
          unauthorized.delete(listener)
        }
      },
      settings: (scope) => send<Layer>(scoped('settings', scope)),
      writeSetting: (scope, key, value) => put<Layer>(scoped('settings', scope), { key, value }),
      history: (scope) => send<Change[]>(scoped('settings/history', scope)),
      useFile: (scope, keys) => post<Layer>(scoped('settings/use-file', scope), { keys }),
      memory: {
        memories: async () => (await send<{ memories: MemoryRow[] }>('memory')).memories,
        proposals: async () => (await send<{ proposals: Proposal[] }>('memory/proposals')).proposals,
        evidence: async (id) => (await send<{ evidence: Evidence[] }>(`${proposalPath(id)}/evidence`)).evidence,
        approve: (id) => post<MemoryRow>(`${proposalPath(id)}/approve`),
        decline: (id) => post<Proposal>(`${proposalPath(id)}/decline`),
        edit: (id, text) => put<MemoryRow>(`memory/${encodeURIComponent(id)}`, { text }),
        remove: (id) => send<void>(`memory/${encodeURIComponent(id)}`, { method: 'DELETE' }),
      },
    },
  }
}

/** The backend's reason for a refusal: FastAPI's `detail`, a string or a list of field errors. */
async function reason(response: Response): Promise<string> {
  const fallback = `${response.status} ${response.statusText}`.trim()
  let body: unknown
  try {
    body = await response.json()
  } catch {
    return fallback
  }
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => [Array.isArray(d.loc) ? d.loc.join('.') : null, d.msg].filter(Boolean).join(': '))
      .join('; ')
  }
  return fallback
}
