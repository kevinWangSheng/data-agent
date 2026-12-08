// Under a chat turn that ended: what became of the memories it proposed (memory ticket 180, decision
// M9). The run's candidates are read once the turn ends (`GET /api/runs/{id}/memory`); each says
// whether the proposal was saved (stored for an organisation admin's approval, or decided since)
// or not (a duplicate, refused with the server's reason, or dropped with a turn that did not
// finish well). A turn that proposed nothing, and a first read that fails (a server without the
// route), show nothing; a later read that fails counts as one of the reads, and if the last one
// fails an unsaved candidate shows as not confirmed, never as not saved.

import { useEffect, useState } from 'react'

import type { RunProposal } from '../data/source'
import type { RunStatus } from '../run-view/model'

/** How often a successful turn's candidates are read again while some are not stored yet, the
 *  first `RETRY_MS` after the last read, each wait twice the one before (about a minute in all):
 *  the server stores them only once the run's process has exited, after the turn's `result`
 *  event. Meanwhile they show as being checked; still unsaved after the last read, as not saved
 *  (the server stores no candidate of a run that did not end with an answer, M9); the last read
 *  failing, as not confirmed. A read that fails before then counts as one of the reads. */
const RETRIES = 6
const RETRY_MS = 1000

/** Statuses of a proposal that was stored for review (the server's `SAVED`). */
const SAVED = new Set(['pending', 'approved', 'declined'])

export function ProposalStatus({
  runId,
  status,
  load,
  retryMs = RETRY_MS,
}: {
  runId: string
  status: RunStatus
  load: (runId: string) => Promise<RunProposal[]>
  retryMs?: number
}) {
  const [proposals, setProposals] = useState<RunProposal[] | null>(null)
  /** Whether an unsaved candidate is to be read again. */
  const [checking, setChecking] = useState(false)
  /** Whether the last read failed while a candidate still read unsaved: not known, not "not saved". */
  const [lastReadFailed, setLastReadFailed] = useState(false)
  const ended = status !== 'running'

  useEffect(() => {
    if (!ended) return
    let gone = false
    let timer: ReturnType<typeof setTimeout> | undefined
    /** The last answer read: a read that fails after it keeps it and counts as one of the reads. */
    let last: RunProposal[] | null = null
    const read = async (left: number, wait: number) => {
      let rows: RunProposal[] | null = null
      try {
        rows = await load(runId)
      } catch {
        // The first read failing (a server without the route) shows nothing; a later one keeps
        // the last answer and reads again.
        if (gone) return
        if (!last) {
          setChecking(false)
          return
        }
      }
      if (gone) return
      if (rows) {
        last = rows
        setProposals(rows)
      }
      const hasUnsaved = status === 'success' && last !== null && last.some((p) => p.status === 'unsaved')
      const again = hasUnsaved && left > 0
      setChecking(again)
      // Out of reads with the last one failed: what became of an unsaved candidate is not known.
      setLastReadFailed(hasUnsaved && !again && !rows)
      if (again) timer = setTimeout(() => void read(left - 1, wait * 2), wait)
    }
    void read(RETRIES, retryMs)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [ended, status, runId, load, retryMs])

  if (!ended || !proposals || proposals.length === 0) return null
  return (
    <div data-testid="memory-status" className="flex flex-col gap-1 rounded-md border border-line bg-panel-2 px-3 py-2 text-[12px]">
      <div className="text-[11px] font-semibold text-ink-3">Memory</div>
      {proposals.map((p, i) => {
        const saved = SAVED.has(p.status)
        const pending = checking && p.status === 'unsaved'
        const unconfirmed = lastReadFailed && p.status === 'unsaved'
        const label = saved ? 'Proposal saved' : pending ? 'Checking…' : unconfirmed ? 'Could not confirm' : 'Proposal not saved'
        return (
          <div key={p.id ?? `unsaved-${i}`} data-testid="memory-proposal" data-saved={saved}>
            <span className={`chip ${saved ? 'chip-ok' : pending || unconfirmed ? 'chip-info' : 'chip-na'}`}>{label}</span> <span className="text-ink-2">{p.text ?? '—'}</span>{' '}
            <span className="text-ink-3">({unconfirmed ? 'the server could not be reached; reload the page to see whether it was saved' : whatBecame(p, status, pending)})</span>
          </div>
        )
      })}
    </div>
  )
}

/** What became of a candidate, in words. */
function whatBecame(p: RunProposal, status: RunStatus, pending: boolean): string {
  if (p.status === 'pending') return "waiting for an organisation admin's approval"
  if (p.status === 'approved') return 'approved'
  if (p.status === 'declined') return 'declined by an organisation admin'
  if (p.status === 'duplicate') return 'the same memory is already there or waiting for approval'
  if (p.status === 'rejected') return p.reason ?? 'refused'
  if (p.status === 'unsaved') {
    if (pending) return 'not stored yet'
    return status === 'success' ? 'the server did not store it' : 'the turn did not finish, so its proposals were dropped'
  }
  return p.status
}
