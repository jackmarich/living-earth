import { useEffect, useState } from 'react'
import { Attribution } from '../ui/Attribution'
import { Header } from '../ui/Header'
import { DASH, fmtAgo, fmtBytes, fmtCount, fmtDuration } from '../ui/format'
import { usePoll } from '../ui/usePoll'
import {
  DETECTOR_NAMES,
  FEED_NAMES,
  HEALTH_ACCEPT_STATUS,
  STATUS_POLL_MS,
  apiHealthTile,
  currentError,
  detectorHealth,
  feedHealth,
  fmtLag,
  schedulerLoad,
  type FeedMeta,
  type Health,
  type Status,
} from './statusModel'

function useNow(everyMs: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), everyMs)
    return () => clearInterval(id)
  }, [everyMs])
  return now
}

export function StatusPage() {
  const { data, error, at } = usePoll<Status>('/api/status', STATUS_POLL_MS)
  const health = usePoll<Health>('/api/healthz', STATUS_POLL_MS, { acceptStatus: HEALTH_ACCEPT_STATUS })
  const apiTile = apiHealthTile(health)
  const now = useNow(1000)
  const cov = data?.flight_coverage
  const load = schedulerLoad(cov)
  const detectors = data?.components?.find((c) => c.name === 'analytics')?.detectors ?? []
  const covPct = cov?.tiles && cov.fetched_last_10min != null ? Math.min(1, cov.fetched_last_10min / cov.tiles) : null

  return (
    <div className="status-page">
      <Header state={null} page="status" />
      <main className="status-main">
        <div className="status-intro">
          <h1>System status</h1>
          <p className="dim">
            Live pipeline health. Refreshes every 10 s
            {at > 0 && <span className="mono"> · updated {fmtAgo((now - at) / 1000)}</span>}
            {error && <span className="warn"> · {data ? 'stale: ' : ''}API unreachable ({error})</span>}
          </p>
        </div>

        <section className="tiles">
          <Tile k="API" v={apiTile.value} tone={apiTile.tone} sub={apiTile.sub} />
          <Tile k="Uptime" v={fmtDuration(data?.uptime_s)} sub="API process" />
          <Tile k="Events today" v={fmtCount(data?.events_today)} sub="since 00:00 UTC" />
          <Tile k="Events ingested" v={fmtCount(data?.events_total)} sub="all time" />
          <Tile k="Database" v={fmtBytes(data?.db_size_bytes)} sub="TimescaleDB + PostGIS" />
        </section>

        <section className="panel status-block">
          <h2 className="label">Feeds</h2>
          <div className="table-wrap">
            <table className="feeds">
              <thead>
                <tr>
                  <th>Feed</th>
                  <th>Last success</th>
                  <th className="r">Events / min</th>
                  <th className="r">Median lag</th>
                  <th className="r">
                    Events,
                    <br />
                    all time
                  </th>
                  <th className="r">
                    Upstream
                    <br />
                    errors, 24 h
                  </th>
                  <th className="r">
                    Internal
                    <br />
                    errors, 24 h
                  </th>
                </tr>
              </thead>
              <tbody>
                {(data?.feeds ?? []).map((f) => {
                  const meta: FeedMeta = FEED_NAMES[f.source] ?? { name: f.source, what: '', href: '' }
                  const h = feedHealth(f, now)
                  return (
                    <tr key={f.source}>
                      <td>
                        <span className={`dot ${h}`} aria-label={h} />
                        <a href={meta.href} target="_blank" rel="noreferrer" className="feed-name">
                          {meta.name}
                        </a>
                        <div className="dim small">{meta.what}</div>
                        {meta.note && <div className="dim small">{meta.note}</div>}
                      </td>
                      <td className="mono">{f.last_ok_at ? fmtAgo((now - Date.parse(f.last_ok_at)) / 1000) : DASH}</td>
                      <td className="mono r">{f.events_per_min == null ? DASH : f.events_per_min.toFixed(1)}</td>
                      <td className="mono r">{fmtLag(f.median_lag_s)}</td>
                      <td className="mono r">{fmtCount(data?.events_total_by_source[f.source])}</td>
                      <td className={`mono r ${f.errors_24h?.upstream ? 'amber' : ''}`}>
                        {f.errors_24h ? fmtCount(f.errors_24h.upstream) : DASH}
                      </td>
                      <td className={`mono r ${f.errors_24h?.internal ? 'bad' : ''}`}>
                        {f.errors_24h ? fmtCount(f.errors_24h.internal) : DASH}
                      </td>
                    </tr>
                  )
                })}
                {!data && (
                  <tr>
                    <td colSpan={7} className="dim">
                      {error ? 'Status unavailable.' : 'Loading…'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <p className="dim small note">
            Upstream errors are the source failing (HTTP error, timeout, bad payload); they do not count as our
            downtime. Internal errors are our own collector failing.
          </p>
        </section>

        <section className="panel status-block">
          <h2 className="label">Internal components</h2>
          <h3 className="small">Analytics</h3>
          <div className="table-wrap">
            <table className="feeds">
              <thead>
                <tr>
                  <th>Detector</th>
                  <th className="r">Interval</th>
                  <th>Last run</th>
                  <th className="r">Found</th>
                  <th className="r">Duration</th>
                  <th>Last error</th>
                </tr>
              </thead>
              <tbody>
                {detectors.map((d) => {
                  const meta = DETECTOR_NAMES[d.name] ?? { name: d.name, what: '' }
                  const h = detectorHealth(d, now)
                  const err = currentError(d)
                  return (
                    <tr key={d.name}>
                      <td>
                        <span className={`dot ${h}`} aria-label={h} />
                        {meta.name}
                        <div className="dim small">{meta.what}</div>
                      </td>
                      <td className="mono r">{d.interval_s ? fmtDuration(d.interval_s) : DASH}</td>
                      <td className="mono">{d.last_ok_at ? fmtAgo((now - Date.parse(d.last_ok_at)) / 1000) : DASH}</td>
                      <td className="mono r">{fmtCount(d.last_n)}</td>
                      <td className="mono r">{d.duration_ms == null ? DASH : `${fmtCount(d.duration_ms)} ms`}</td>
                      <td className={err ? 'bad' : 'dim'}>{err ?? DASH}</td>
                    </tr>
                  )
                })}
                {detectors.length === 0 && (
                  <tr>
                    <td colSpan={6} className="dim">
                      {error ? 'Status unavailable.' : 'Loading…'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <p className="dim small note">
            Runs in its own container, reading the same database. If a detector stops, the API reports unusual activity
            as paused instead of none.
          </p>
        </section>

        <section className="panel status-block">
          <h2 className="label">Flight tile coverage</h2>
          <div className="coverage">
            <div>
              <div className="mono big">
                {fmtCount(cov?.fetched_last_10min)}
                <span className="dim"> / {fmtCount(cov?.tiles)}</span>
              </div>
              <div className="dim small">tiles fetched in the last 10 min</div>
            </div>
            <div>
              <div className="mono big">{fmtDuration(cov?.median_age_s)}</div>
              <div className="dim small">median tile age</div>
            </div>
            <div>
              <div className={`mono big ${load.tone === 'amber' ? 'amber' : ''}`}>{load.value}</div>
              <div className="dim small">scheduler demand / budget · {load.sub}</div>
            </div>
          </div>
          <div className="meter" aria-hidden="true">
            <i style={{ width: `${(covPct ?? 0) * 100}%` }} />
          </div>
          <p className="dim small note">
            adsb.fi has no world endpoint, so the world is covered by overlapping 250 NM circles, polled at most once
            per 1.1 s, most overdue first. Busy tiles are due every 2.5 min, sparse ones every 7.5 min, empty ones
            hourly; when demand exceeds the budget every interval stretches by the same factor.
          </p>
        </section>
      </main>
      <Attribution />
    </div>
  )
}

function Tile({ k, v, sub, tone }: { k: string; v: string; sub?: string; tone?: 'ok' | 'bad' }) {
  return (
    <div className="panel tile">
      <span className="label">{k}</span>
      <span className={`mono big ${tone ?? ''}`}>{v}</span>
      {sub && <span className="dim small">{sub}</span>}
    </div>
  )
}
