import type { ReactNode } from 'react'
import {
  anomalyCss,
  anomalyDuration,
  liveTypes,
  learningText,
  unusualCountText,
  unusualStatusText,
  type AnomaliesResponse,
  type Anomaly,
} from '../anomalies/model'
import { VESSEL_CATS, VESSEL_CAT_LABEL, fireColor, vesselColor } from '../layers/colors'
import { fmtAgo, fmtCount } from './format'
import { usePoll } from './usePoll'

export interface StatsNow {
  aircraft: number
  earthquakes_24h: number
  largest_quake_24h: { id: string; mag: number; place: string | null; t: number } | null
  regions: { name: string; aircraft: number }[]
  /** Live ships, total and by category (`shared/ais.py` categories). */
  vessels?: { total: number; by_cat: Partial<Record<string, number>> }
  /** Live fire cells (0.1°, last 24 h), their detections, and cells by region. */
  fires?: { cells: number; detections_24h: number; by_region: Record<string, number> }
}

/** Bar color for fire regions: the orange of a 10 MW fire. */
const FIRE_BAR = `rgb(${fireColor(10).join(' ')} / 0.75)`

export const STATS_POLL_MS = 10_000

export function RightNowPanel({
  nowSec,
  onSelectQuake,
  anomalies,
  anomaliesError,
  onSelectAnomaly,
  replaying = false,
}: {
  nowSec: number
  onSelectQuake: (id: string) => void
  anomalies: AnomaliesResponse | null
  anomaliesError: string | null
  onSelectAnomaly: (a: Anomaly) => void
  /** These figures are always live: during a replay say so, so they aren't read as the replayed moment. */
  replaying?: boolean
}) {
  const { data, error } = usePoll<StatsNow>('/api/stats/now', STATS_POLL_MS)
  const regions = data ? [...data.regions].sort((a, b) => b.aircraft - a.aircraft) : []
  const top = Math.max(1, ...regions.map((r) => r.aircraft))
  const big = data?.largest_quake_24h
  const byCat = data?.vessels?.by_cat ?? {}
  const shipCats = VESSEL_CATS.map((c) => [c, byCat[c] ?? 0] as const)
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1])
  const topCat = Math.max(1, ...shipCats.map(([, n]) => n))
  const fireRegions = Object.entries(data?.fires?.by_region ?? {})
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1])
  const topFire = Math.max(1, ...fireRegions.map(([, n]) => n))
  return (
    <section className={`panel rightnow${replaying ? ' live-only' : ''}`} aria-label={replaying ? 'Live now' : 'Right now'}>
      <h2 className="label">
        {replaying ? 'Live now' : 'Right now'} {error && !data && <span className="warn">offline</span>}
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
        <div>
          <dt>Ships tracked</dt>
          <dd className="mono big">{fmtCount(data?.vessels?.total)}</dd>
        </div>
        <div>
          <dt title="0.1° cells with a satellite fire detection in the last 24 h">Fire cells · 24 h</dt>
          <dd className="mono big">{fmtCount(data?.fires?.cells)}</dd>
        </div>
      </dl>
      <Fold title="Unusual right now" peek={unusualCountText(true, anomalies, anomaliesError)}>
        <UnusualList
          data={anomalies}
          error={anomaliesError}
          nowSec={nowSec}
          disabled={replaying}
          onSelect={onSelectAnomaly}
        />
      </Fold>
      {big && (
        <Fold title="Largest quake · 24 h" peek={`M${big.mag.toFixed(1)}`}>
          <button type="button" className="largest" onClick={() => onSelectQuake(big.id)}>
            <span className="largest-row">
              <span className="mono mag">M{big.mag.toFixed(1)}</span>
              <span className="place">{big.place ?? 'Unknown location'}</span>
            </span>
            <span className="dim mono small">{fmtAgo(nowSec - big.t)}</span>
          </button>
        </Fold>
      )}
      {shipCats.length > 0 && (
        <Fold title="Ships by type">
          <Bars
            rows={shipCats.map(([cat, n]) => ({
              key: cat,
              name: VESSEL_CAT_LABEL[cat],
              n,
              color: `rgb(${vesselColor(cat).join(' ')} / 0.75)`,
            }))}
            top={topCat}
          />
        </Fold>
      )}
      {fireRegions.length > 0 && (
        <Fold title="Fires by region">
          <Bars rows={fireRegions.map(([name, n]) => ({ key: name, name, n, color: FIRE_BAR }))} top={topFire} />
        </Fold>
      )}
      {regions.length > 0 && (
        <Fold title="Flights by region">
          <Bars rows={regions.map((r) => ({ key: r.name, name: r.name, n: r.aircraft }))} top={top} />
        </Fold>
      )}
    </section>
  )
}

/** A section that starts closed; its title (and an optional headline value) stays visible. */
function Fold({ title, peek, children }: { title: string; peek?: string; children: ReactNode }) {
  return (
    <details className="fold">
      <summary>
        <span className="label">{title}</span>
        {peek && <span className="mono peek">{peek}</span>}
      </summary>
      <div className="fold-body">{children}</div>
    </details>
  )
}

function UnusualList({
  data,
  error,
  nowSec,
  disabled,
  onSelect,
}: {
  data: AnomaliesResponse | null
  error: string | null
  nowSec: number
  disabled: boolean
  onSelect: (a: Anomaly) => void
}) {
  const status = unusualStatusText(data, error, nowSec)
  const learning = learningText(data)
  const active = (data?.anomalies ?? []).filter((a) => !a.ended).sort((a, b) => b.started_at - a.started_at)
  const live = liveTypes(data, error)
  return (
    <>
      {status && <p className="warn small unusual-status">{status}</p>}
      {!data && !status && <p className="dim small">{error ? 'Detection status unknown' : 'Loading…'}</p>}
      {data && active.length === 0 && live.length > 0 && <p className="dim small">Nothing unusual right now.</p>}
      {active.length > 0 && (
        <ul className="unusual-list">
          {active.map((a) => (
            <li key={a.id}>
              <button type="button" className="unusual-item" disabled={disabled} onClick={() => onSelect(a)}>
                <i style={{ background: anomalyCss(a.type) }} aria-hidden="true" />
                <span className="ulabel" title={a.label}>{a.label}</span>
                <span className="dim mono small">{anomalyDuration(a, nowSec, live.includes(a.type))}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {learning && <p className="dim small unusual-foot">{learning}</p>}
    </>
  )
}

interface Bar {
  key: string
  name: string
  n: number
  /** Bar fill; the default is the flight teal from the stylesheet. */
  color?: string
}

function Bars({ rows, top }: { rows: Bar[]; top: number }) {
  return (
    <ul className="bars">
      {rows.map((r) => (
        <li key={r.key}>
          <span className="rname">{r.name}</span>
          <span className="rbar" aria-hidden="true">
            <i style={{ width: `${(r.n / top) * 100}%`, ...(r.color ? { background: r.color } : {}) }} />
          </span>
          <span className="mono rnum">{fmtCount(r.n)}</span>
        </li>
      ))}
    </ul>
  )
}
