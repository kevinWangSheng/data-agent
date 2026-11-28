// The run's effective config in the Config block (ticket 149): the `config` event's hash and the
// config files it merged, and the full config as TOML behind a toggle. A run without the event
// (before ticket 146, or a replay sample without it) reads "not recorded".

import { CopyButton } from '../code/chat-code'
import type { EffectiveConfig } from '../run-view/model'
import { Caret, Pre } from './ui'

const NOT_RECORDED = 'not recorded'
/** As many hex digits as a short git hash: enough to tell two configs apart at a glance. */
const SHORT_HASH = 12

const fileName = (path: string) => path.split(/[\\/]/).pop() || path

/** The `config hash` and `config files` rows of the Config block's `dl.kv`. */
export function EffectiveConfigRows({ config }: { config: EffectiveConfig | null }) {
  const sha = config?.sha256 ?? null
  const files = config?.files ?? null
  return (
    <>
      <dt>config hash</dt>
      <dd>
        {sha === null ? (
          NOT_RECORDED
        ) : (
          <span className="inline-flex items-center gap-1.5">
            <span title={sha}>{sha.slice(0, SHORT_HASH)}</span>
            <CopyButton text={sha} label="Copy hash" />
          </span>
        )}
      </dd>
      <dt>config files</dt>
      <dd>
        {files === null
          ? NOT_RECORDED
          : files.length === 0
            ? 'none (code defaults)'
            : files.map((path, i) => (
                <span key={`${i}-${path}`}>
                  {i > 0 && ' → '}
                  <span title={path}>{fileName(path)}</span>
                </span>
              ))}
      </dd>
    </>
  )
}

/** The full effective config, closed until clicked; nothing when the event has no text. */
export function EffectiveConfigText({ config }: { config: EffectiveConfig | null }) {
  if (config?.text == null) return null
  return (
    <details className="mt-1.5" data-testid="effective-config">
      <summary className="text-[11px] text-ink-3 flex items-center gap-1">
        <Caret /> effective config (TOML)
      </summary>
      <div className="mt-1">
        <Pre text={config.text} maxHeight={480} />
      </div>
    </details>
  )
}
