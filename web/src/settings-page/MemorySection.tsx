// The settings page's Memory section (memory ticket 180; .scratch/memory decisions.md M12-M14, M21,
// M22): what runs remember of each data source, for the whole deployment, not a layer. Everyone
// sees the active memories of the data sources they may use (the server filters); an org admin
// also sees the queue of pending proposals with their evidence, and approves, declines, edits and
// deletes. Editing is a new memory replacing the old (M12); a pending proposal is not edited. A
// refusal (409: the proposal is no longer pending, the section is full…) shows the server's reason.

import { useCallback, useEffect, useRef, useState } from 'react'

import type { Evidence, MemoryRow, MemorySource, Proposal } from '../data/source'
import { errorText } from '../format'
import { actorLabel, bySource } from './memory'

export function MemorySection({ memory, admin }: { memory: MemorySource; admin: boolean }) {
  const [rows, setRows] = useState<MemoryRow[] | null>(null)
  const [queue, setQueue] = useState<Proposal[] | null>(null)
  /** Each read's failure on its own, so one read's success does not hide the other's failure. */
  const [rowsError, setRowsError] = useState<string | null>(null)
  const [queueError, setQueueError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  /** Reads both lists; the queue only for an org admin (anyone else is refused it, M22). */
  const load = useCallback(async () => {
    try {
      setRows(await memory.memories())
      setRowsError(null)
    } catch (e: unknown) {
      setRowsError(errorText(e))
    }
    if (!admin) return
    try {
      setQueue(await memory.proposals())
      setQueueError(null)
    } catch (e: unknown) {
      setQueueError(errorText(e))
    }
  }, [memory, admin])

  useEffect(() => {
    void load()
  }, [load])

  /** Makes a change; whether it worked or not, the lists are read again (another admin may have
   *  acted meanwhile). Answers whether it worked. */
  const act = async (call: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true)
    setError(null)
    let done = false
    try {
      await call()
      done = true
    } catch (e: unknown) {
      setError(errorText(e))
    }
    await load()
    setBusy(false)
    return done
  }

  return (
    <section className="pane" aria-label="Memory" data-testid="memory">
      <h2 className="text-[13px] font-semibold px-3 pt-2.5">Memory</h2>
      <p className="px-3 text-[11.5px] text-ink-3">
        What runs are given about each data source, kept for the whole deployment. Runs propose memories; an organisation admin approves them. A change holds for conversations started after it.
      </p>
      {error && (
        <div className="banner banner-fail mx-3 mt-2 text-[12px]" role="alert" data-testid="memory-error">
          {error}
        </div>
      )}
      {rowsError && <div className="px-3 pt-2 text-[12px] text-fail">Could not load the memories{rows ? ' again; these may be out of date' : ''}: {rowsError}</div>}
      {queueError && <div className="px-3 pt-2 text-[12px] text-fail">Could not load the proposals{queue ? ' again; these may be out of date' : ''}: {queueError}</div>}
      {rows && <ActiveMemories rows={rows} admin={admin} busy={busy} act={act} memory={memory} />}
      {admin && queue && <Queue queue={queue} busy={busy} act={act} memory={memory} />}
    </section>
  )
}

type Act = (call: () => Promise<unknown>) => Promise<boolean>

function ActiveMemories({ rows, admin, busy, act, memory }: { rows: MemoryRow[]; admin: boolean; busy: boolean; act: Act; memory: MemorySource }) {
  if (rows.length === 0) {
    return (
      <div className="px-3 py-2.5 text-[12px] text-ink-3" data-testid="memory-active">
        No memory yet.
      </div>
    )
  }
  return (
    <div data-testid="memory-active" className="pb-1">
      {bySource(rows).map(([source, lines]) => (
        <div key={source}>
          <h3 className="mono px-3 pt-2 text-[12px] font-semibold" data-testid="memory-source">
            {source}
          </h3>
          <table className="runs-tbl w-full text-[12px]">
            <thead>
              <tr>
                <th className="w-[12%]">Kind</th>
                <th>Text</th>
                {admin && <th className="w-[18%]">Made by</th>}
                {admin && <th className="w-[16%]" />}
              </tr>
            </thead>
            <tbody>
              {lines.map((row) => (
                <MemoryLine key={row.id} row={row} admin={admin} busy={busy} act={act} memory={memory} />
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

function MemoryLine({ row, admin, busy, act, memory }: { row: MemoryRow; admin: boolean; busy: boolean; act: Act; memory: MemorySource }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(row.text)
  const save = async () => {
    if (await act(() => memory.edit(row.id, text))) setEditing(false)
  }
  return (
    <tr data-testid={`memory-${row.id}`}>
      <td className="align-top">{row.kind}</td>
      <td className="align-top">
        {editing ? (
          <textarea aria-label={`Text of memory ${row.id}`} className="mono text-[12px] rounded-md border border-line-2 bg-panel-2 px-2 py-0.5 w-full min-h-[52px]" value={text} onChange={(e) => setText(e.target.value)} />
        ) : (
          row.text
        )}
      </td>
      {admin && <td className="align-top mono text-ink-3">{row.created_by === undefined ? '—' : actorLabel(row.created_by)}</td>}
      {admin && (
        <td className="align-top">
          <span className="flex gap-1.5 justify-end">
            {editing ? (
              <>
                <button type="button" className="btn btn-sm" disabled={busy || !text.trim()} onClick={() => void save()}>
                  Save
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => {
                    setEditing(false)
                    setText(row.text)
                  }}
                >
                  Cancel
                </button>
              </>
            ) : (
              <>
                <button type="button" className="btn btn-sm" disabled={busy} onClick={() => setEditing(true)} title="Replace this memory with a new text">
                  Edit
                </button>
                <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void act(() => memory.remove(row.id))}>
                  Delete
                </button>
              </>
            )}
          </span>
        </td>
      )}
    </tr>
  )
}

function Queue({ queue, busy, act, memory }: { queue: Proposal[]; busy: boolean; act: Act; memory: MemorySource }) {
  return (
    <div data-testid="memory-queue" className="px-3 pb-3 pt-2 flex flex-col gap-2">
      <h3 className="text-[12.5px] font-semibold">Waiting for approval</h3>
      {queue.length === 0 ? (
        <div className="text-[12px] text-ink-3">No proposal is waiting.</div>
      ) : (
        queue.map((p) => <ProposalCard key={p.id} proposal={p} busy={busy} act={act} memory={memory} />)
      )}
    </div>
  )
}

function ProposalCard({ proposal, busy, act, memory }: { proposal: Proposal; busy: boolean; act: Act; memory: MemorySource }) {
  const [evidence, setEvidence] = useState<Evidence[] | null>(null)
  const [open, setOpen] = useState(false)
  const [evidenceError, setEvidenceError] = useState<string | null>(null)
  /** A read of the evidence on its way: opening again meanwhile does not ask twice. */
  const reading = useRef(false)
  const toggle = async () => {
    const next = !open
    setOpen(next)
    if (!next || evidence || reading.current) return
    reading.current = true
    try {
      setEvidence(await memory.evidence(proposal.id))
      setEvidenceError(null)
    } catch (e: unknown) {
      setEvidenceError(errorText(e))
    } finally {
      reading.current = false
    }
  }
  return (
    <div className="rounded-md border border-line p-2.5 flex flex-col gap-1.5 text-[12px]" data-testid={`proposal-${proposal.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="mono font-semibold">{proposal.source ?? '—'}</span>
        <span className="chip chip-na">{proposal.kind ?? '—'}</span>
        {proposal.previously && (
          <span className="chip chip-deny" data-testid="proposal-previously">
            previously {proposal.previously}
          </span>
        )}
        {proposal.replaces !== null && <span className="text-ink-3">replaces memory #{proposal.replaces}</span>}
      </div>
      <div className="text-[13px]">{proposal.text}</div>
      <div className="flex flex-wrap gap-x-4 gap-y-0.5 text-[11.5px] text-ink-3">
        <span>
          Run started by{' '}
          <span className="mono" data-testid="proposal-started-by">
            {actorLabel(proposal.started_by)}
          </span>
        </span>
        <span>
          Cited messages from{' '}
          <span className="mono" data-testid="proposal-senders">
            {proposal.senders.length === 0 ? '—' : proposal.senders.map(actorLabel).join(', ')}
          </span>
        </span>
        <span>
          Run <span className="mono">{proposal.run_id}</span>
        </span>
      </div>
      <div className="flex gap-1.5">
        <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => void toggle()}>
          Evidence
        </button>
        <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => void act(() => memory.approve(proposal.id))}>
          Approve
        </button>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void act(() => memory.decline(proposal.id))}>
          Decline
        </button>
      </div>
      {open && evidenceError && <div className="text-fail">Could not load the evidence: {evidenceError}</div>}
      {open && !evidence && !evidenceError && <div className="text-ink-3">Loading the evidence…</div>}
      {open && evidence && <EvidenceView evidence={evidence} />}
    </div>
  )
}

function EvidenceView({ evidence }: { evidence: Evidence[] }) {
  return (
    <ul className="flex flex-col gap-1.5" data-testid="evidence">
      {evidence.map((e) => (
        <li key={e.ref} className="rounded border border-line bg-panel-2 p-2">
          <div className="mono text-[11px] text-ink-3">{e.ref}</div>
          {e.kind === 'message' && (
            <div>
              <span className="mono text-ink-3">{e.sender === null ? 'unknown sender' : actorLabel(e.sender)}:</span> <span className="whitespace-pre-wrap">{e.text}</span>
            </div>
          )}
          {e.kind === 'query' && (
            <div className="flex flex-col gap-1">
              <div className="text-ink-3">
                Query on <span className="mono">{e.source ?? '—'}</span>
              </div>
              {e.sql && <pre className="mono text-[11px] whitespace-pre-wrap">{e.sql}</pre>}
              <pre className="mono text-[11px] whitespace-pre-wrap max-h-48 overflow-auto">{e.result}</pre>
            </div>
          )}
          {e.kind === null && <div className="text-ink-3">The run's events do not hold this.</div>}
        </li>
      ))}
    </ul>
  )
}
