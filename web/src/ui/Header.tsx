import { useEffect, useState } from 'react'
import type { ConnectionState } from '../live/LiveClient'
import { fmtReplayTime, fmtUtcClock } from './format'

function UtcClock() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  return (
    <span className="hdr-clock mono" aria-label="UTC time">
      {fmtUtcClock(now)} <span className="dim">UTC</span>
    </span>
  )
}

/** The replay clock, redrawn every second (at 60x that is a minute of replay). */
function ReplayClock({ nowSec }: { nowSec: () => number }) {
  const [, redraw] = useState(0)
  useEffect(() => {
    const id = setInterval(() => redraw((n) => n + 1), 1000)
    return () => clearInterval(id)
  }, [])
  return (
    <span className="hdr-clock mono" aria-label="Replay time, UTC">
      {fmtReplayTime(nowSec())} <span className="dim">UTC</span>
    </span>
  )
}

export function Header({
  state,
  page,
  everLive = true,
  replayClock = null,
}: {
  state: ConnectionState | null
  page: 'globe' | 'status' | 'data'
  /** False until the first live connection: shows "Connecting" instead of "Reconnecting". */
  everLive?: boolean
  /** Set while replaying: the state reads "Replay" and the clock shows replay time. */
  replayClock?: (() => number) | null
}) {
  return (
    <header className="hdr">
      <a className="hdr-mark" href="/" aria-label="Living Earth, live globe">
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeWidth="1.2" />
          <ellipse cx="8" cy="8" rx="2.6" ry="6.25" fill="none" stroke="currentColor" strokeWidth="0.9" opacity="0.6" />
          <path d="M1.9 6h12.2M1.9 10h12.2" stroke="currentColor" strokeWidth="0.9" opacity="0.6" />
        </svg>
        <span>Living Earth</span>
      </a>
      <nav className="hdr-right">
        {replayClock ? (
          <span className="hdr-state replay" role="status">
            <i aria-hidden="true" />
            Replay
          </span>
        ) : (
          state && (
            <span className={`hdr-state ${state}`} role="status">
              <i aria-hidden="true" />
              {state === 'live' ? 'Live' : everLive ? 'Reconnecting' : 'Connecting'}
            </span>
          )
        )}
        {replayClock ? <ReplayClock nowSec={replayClock} /> : <UtcClock />}
        {page !== 'data' && (
          <a className="hdr-link" href="/data">
            About the data
          </a>
        )}
        {page !== 'status' && (
          <a className="hdr-link" href="/status">
            Status
          </a>
        )}
        {page !== 'globe' && (
          <a className="hdr-link" href="/">
            Globe
          </a>
        )}
      </nav>
    </header>
  )
}
