import { fmtAgo, fmtCount } from './format'
import { usePoll } from './usePoll'

export interface StatsNow {
  aircraft: number
  earthquakes_24h: number
  largest_quake_24h: { id: string; mag: number; place: string | null; t: number } | null
  regions: { name: string; aircraft: number }[]
}

export const STATS_POLL_MS = 10_000

export function RightNowPanel({
  nowSec,
  onSelectQuake,
}: {
  nowSec: number
  onSelectQuake: (id: string) => void
}) {
  const { data, error } = usePoll<StatsNow>('/api/stats/now', STATS_POLL_MS)
  const regions = data ? [...data.regions].sort((a, b) => b.aircraft - a.aircraft) : []
  const top = Math.max(1, ...regions.map((r) => r.aircraft))
  const big = data?.largest_quake_24h
  return (
    <section className="panel rightnow" aria-label="Right now">
      <h2 className="label">
        Right now {error && !data && <span className="warn">offline</span>}
      </h2>
      <dl className="kpis">
        <div>
          <dt>Flights tracked</dt>
          <dd className="mono big">{fmtCount(data?.aircraft)}</dd>
        </div>
        <div>
          <dt>Quakes · 24 h</dt>
          <dd className="mono big">{fmtCount(data?.earthquakes_24h)}</dd>
        </div>
      </dl>
      {big && (
        <button type="button" className="largest" onClick={() => onSelectQuake(big.id)}>
          <span className="label">Largest quake · 24 h</span>
          <span className="largest-row">
            <span className="mono mag">M{big.mag.toFixed(1)}</span>
            <span className="place">{big.place ?? 'Unknown location'}</span>
          </span>
          <span className="dim mono small">{fmtAgo(nowSec - big.t)}</span>
        </button>
      )}
      {regions.length > 0 && (
        <div className="regions">
          <span className="label">Flights by region</span>
          <ul>
            {regions.map((r) => (
              <li key={r.name}>
                <span className="rname">{r.name}</span>
                <span className="rbar" aria-hidden="true">
                  <i style={{ width: `${(r.aircraft / top) * 100}%` }} />
                </span>
                <span className="mono rnum">{fmtCount(r.aircraft)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
