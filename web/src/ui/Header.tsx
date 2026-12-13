import { useEffect, useState } from 'react'
import type { ConnectionState } from '../live/LiveClient'
import { fmtUtcClock } from './format'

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

export function Header({
  state,
  page,
  everLive = true,
}: {
  state: ConnectionState | null
  page: 'globe' | 'status'
  /** False until the first live connection: shows "Connecting" instead of "Reconnecting". */
  everLive?: boolean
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
        {state && (
          <span className={`hdr-state ${state}`} role="status">
            <i aria-hidden="true" />
            {state === 'live' ? 'Live' : everLive ? 'Reconnecting' : 'Connecting'}
          </span>
        )}
        <UtcClock />
        {page === 'globe' ? (
          <a className="hdr-link" href="/status">
            Status
          </a>
        ) : (
          <a className="hdr-link" href="/">
            Globe
          </a>
        )}
      </nav>
    </header>
  )
}
