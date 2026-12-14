import type { Kind } from '../live/protocol'
import { ALTITUDE_LEGEND, DEPTH_LEGEND, FIRE_LEGEND, STORM_LEGEND, VESSEL_LEGEND } from '../layers/colors'
import { ANOMALY_NAME, ANOMALY_SHORT_NAME, ANOMALY_TYPES, anomalyCss } from '../anomalies/model'
import { fmtCount } from './format'
import { STORM_EMPTY_TEXT, stormCountText } from './stormInfo'

const gradient = (stops: readonly (readonly [number, string])[]) => {
  const lo = stops[0][0]
  const hi = stops[stops.length - 1][0]
  return `linear-gradient(90deg, ${stops.map(([v, c]) => `${c} ${(((v - lo) / (hi - lo)) * 100).toFixed(1)}%`).join(', ')})`
}

/** FRP stops placed on a log axis (1, 10, 100, 1000 MW are evenly spaced). */
const FIRE_LOG_LEGEND = FIRE_LEGEND.map(([v, c]) => [Math.log10(v), c] as const)

export function LayersPanel({
  kinds,
  counts,
  onToggle,
  unusual,
}: {
  kinds: Kind[]
  counts: Record<Kind, number>
  onToggle: (kind: Kind) => void
  /** The Unusual layer is not a live Kind: it comes from /api/anomalies. */
  unusual: { on: boolean; text: string; onToggle: () => void }
}) {
  const on = (k: Kind) => kinds.includes(k)
  return (
    <section className="panel layers" aria-label="Layers">
      <h2 className="label">Layers</h2>
      <ul>
        <li>
          <button type="button" className="toggle" aria-pressed={on('aircraft')} onClick={() => onToggle('aircraft')}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Flights</span>
            <span className="num mono">{on('aircraft') ? fmtCount(counts.aircraft) : 'off'}</span>
          </button>
          {on('aircraft') && (
            <div className="legend">
              <div className="bar" style={{ background: gradient(ALTITUDE_LEGEND) }} />
              <div className="ticks mono">
                <span>0</span>
                <span>20k</span>
                <span>40k ft</span>
              </div>
            </div>
          )}
        </li>
        <li>
          <button type="button" className="toggle" aria-pressed={on('earthquake')} onClick={() => onToggle('earthquake')}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Earthquakes</span>
            <span className="num mono">{on('earthquake') ? fmtCount(counts.earthquake) : 'off'}</span>
          </button>
          {on('earthquake') && (
            <div className="legend">
              <div className="bar" style={{ background: gradient(DEPTH_LEGEND) }} />
              <div className="ticks mono">
                <span>0</span>
                <span>350</span>
                <span>700 km</span>
              </div>
            </div>
          )}
        </li>
        <li>
          <button type="button" className="toggle" aria-pressed={on('vessel')} onClick={() => onToggle('vessel')}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Ships</span>
            <span className="num mono">{on('vessel') ? fmtCount(counts.vessel) : 'off'}</span>
          </button>
          {on('vessel') && (
            <ul className="legend cats" aria-label="Ship categories">
              {VESSEL_LEGEND.map((e) => (
                <li key={e.label}>
                  <i style={{ background: e.css }} aria-hidden="true" />
                  {e.label}
                </li>
              ))}
            </ul>
          )}
        </li>
        <li>
          <button type="button" className="toggle" aria-pressed={on('fire')} onClick={() => onToggle('fire')}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Fires</span>
            <span className="num mono" title="Active 0.1° cells, last 24 h">
              {on('fire') ? fmtCount(counts.fire) : 'off'}
            </span>
          </button>
          {on('fire') && (
            <div className="legend">
              <div className="bar" style={{ background: gradient(FIRE_LOG_LEGEND) }} />
              <div className="ticks mono">
                <span>1</span>
                <span>10</span>
                <span>100</span>
                <span>1000 MW</span>
              </div>
            </div>
          )}
        </li>
        <li>
          <button type="button" className="toggle" aria-pressed={on('storm')} onClick={() => onToggle('storm')}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Storms</span>
            <span className="num mono" title="Active tropical cyclones (GDACS)">
              {stormCountText(on('storm'), counts.storm)}
            </span>
          </button>
          {on('storm') &&
            (counts.storm === 0 ? (
              <p className="legend empty dim small">{STORM_EMPTY_TEXT}</p>
            ) : (
              <ul className="legend cats" aria-label="GDACS alert levels">
                {STORM_LEGEND.map((e) => (
                  <li key={e.alert}>
                    <i style={{ background: e.css }} aria-hidden="true" />
                    {e.label}
                  </li>
                ))}
              </ul>
            ))}
        </li>
        <li>
          <button type="button" className="toggle" aria-pressed={unusual.on} onClick={unusual.onToggle}>
            <span className="sw" aria-hidden="true" />
            <span className="name">Unusual</span>
            <span className="num mono" title="Active unusual-activity alerts">
              {unusual.text}
            </span>
          </button>
          {unusual.on && (
            <ul className="legend cats" aria-label="Unusual activity types">
              {ANOMALY_TYPES.map((t) => (
                <li key={t} title={ANOMALY_NAME[t]}>
                  <i style={{ background: anomalyCss(t) }} aria-hidden="true" />
                  {ANOMALY_SHORT_NAME[t]}
                </li>
              ))}
            </ul>
          )}
        </li>
      </ul>
    </section>
  )
}
