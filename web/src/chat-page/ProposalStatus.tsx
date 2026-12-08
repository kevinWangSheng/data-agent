// Under a chat turn that ended: what became of the memories it proposed (memory ticket 180, decision
// M9). The run's candidates are read once the turn ends (`GET /api/runs/{id}/memory`); each says
// whether the proposal was saved (stored for an organisation admin's approval, or decided since)
// or not (a duplicate, refused with the server's reason, or dropped with a turn that did not
// finish well). A turn that proposed nothing, and a read that fails (a server without the route),
// show nothing.

import { useEffect, useState } from 'react'

import type { RunProposal } from '../data/source'
import type { RunStatus } from '../run-view/model'

/** How often, and how long apart, a successful turn's candidates are read again while some are
 *  not stored yet: the server stores them just after the run ends, so the first read may come
 *  before it has. */
const RETRIES = 3
const RETRY_MS = 2000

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
  const ended = status !== 'running'

  useEffect(() => {
    if (!ended) return
    let gone = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const read = async (left: number) => {
      let rows: RunProposal[]
      try {
        rows = await load(runId)
      } catch {
        return
      }
      if (gone) return
      setProposals(rows)
      if (status === 'success' && left > 0 && rows.some((p) => p.status === 'unsaved')) {
        timer = setTimeout(() => void read(left - 1), retryMs)
      }
    }
    void read(RETRIES)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [ended, status, runId, load, retryMs])

  if (!ended || !proposals || proposals.length === 0) return null
  return (
    <div data-testid="memory-status" className="flex flex-col gap-1 rounded-md border border-line bg-panel-2 px-3 py-2 text-[12px]">
      <div className="text-[11px] font-semibold text-ink-3">Memory</div>
      {proposals.map((p, i) => (
        <div key={p.id ?? `unsaved-${i}`} data-testid="memory-proposal" data-saved={SAVED.has(p.status)}>
          <span className={`chip ${SAVED.has(p.status) ? 'chip-ok' : 'chip-na'}`}>{SAVED.has(p.status) ? 'Proposal saved' : 'Proposal not saved'}</span>{' '}
          <span className="text-ink-2">{p.text ?? '—'}</span> <span className="text-ink-3">({whatBecame(p, status)})</span>
        </div>
      ))}
    </div>
  )
}

/** What became of a candidate, in words. */
function whatBecame(p: RunProposal, status: RunStatus): string {
  if (p.status === 'pending') return "waiting for an organisation admin's approval"
  if (p.status === 'approved') return 'approved'
  if (p.status === 'declined') return 'declined by an organisation admin'
  if (p.status === 'duplicate') return 'the same memory is already there or waiting for approval'
  if (p.status === 'rejected') return p.reason ?? 'refused'
  if (p.status === 'unsaved') return status === 'success' ? 'not stored yet' : 'the turn did not finish, so its proposals were dropped'
  return p.status
}
