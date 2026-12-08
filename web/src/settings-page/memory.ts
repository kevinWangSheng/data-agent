// What the Memory section shows of the server's rows (memory ticket 180; decisions M14, M21).

import type { Actor, MemoryRow } from '../data/source'

/** How the server records local mode and the admin token as the one who did something (M14). */
const LOCAL = 'local'

/** Who did something, as the page names them: local mode and the admin token as one,
 *  "local / token" (M14's 本地 / 令牌); anyone else by their platform user id. */
export function actorLabel(actor: Actor): string {
  return actor === LOCAL ? 'local / token' : actor
}

/** The memories by data source, the sources in name order, each's memories in the server's
 *  order (oldest first). */
export function bySource(rows: readonly MemoryRow[]): [string, MemoryRow[]][] {
  const groups = new Map<string, MemoryRow[]>()
  for (const row of rows) {
    const group = groups.get(row.source)
    if (group) group.push(row)
    else groups.set(row.source, [row])
  }
  return [...groups].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
}
