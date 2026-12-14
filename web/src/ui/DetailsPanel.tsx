import { useEffect, useState, type ReactNode } from 'react'
import type { LiveRow } from '../live/protocol'
import { VESSEL_CAT_LABEL, altitudeColor, depthColor, fireColor, stormColor, vesselColor, type VesselCat } from '../layers/colors'
import type { StormData } from '../layers/stormLayer'
import { DASH, fmtAgo, fmtFeet, fmtHeading, fmtKnots } from './format'
import { icaoCountry } from './icaoCountry'
import { fetchRoute, routeCallsign, routeFits, type Airport, type FlightRoute } from './route'
import { fetchVesselInfo, flagName, navStatusText, type VesselInfo } from './vesselInfo'
import { fireSatellites, type FireDetection } from './fireInfo'
import { fmtWind } from './stormInfo'
import { destinationView, loadPorts, type PortTable } from './ports'
import {
  ANOMALY_NAME,
  activeFor,
  anomalyCaveat,
  anomalyCss,
  anomalySummary,
  portStatusText,
  sparkPath,
  type Anomaly,
  type AnomalyType,
  type PortDetail,
} from '../anomalies/model'
import { usePoll } from './usePoll'

export type Selection =
  | { kind: 'aircraft' | 'earthquake' | 'vessel' | 'fire' | 'storm'; id: string }
  | { kind: 'anomaly'; id: string }

export interface AircraftDetails {
  id: string
  callsign: string | null
  alt_m: number | null
  speed_ms: number | null
  heading_deg: number | null
  on_ground: boolean | null
  t: number
  track: [number, number, number][]
}

export interface VesselDetails {
  id: string
  lon: number
  lat: number
  speed_ms: number | null
  heading_deg: number | null
  t: number
  name: string | null
  cat: string | null
  flag: string | null
  /** 6 h of stored positions, oldest first: [lon, lat, epochSec]. */
  track: [number, number, number][]
  attrs: {
    type?: number
    class?: string
    length?: number
    beam?: number
    nav_status?: number
    /** Upstream feed of the latest report (the tile's `source`). */
    upstream?: string
  }
}

export interface FireDetails {
  /** The 0.1° cell, "round(lat*10):round(lon*10)". */
  id: string
  lon: number
  lat: number
  frp: number | null
  n: number
  t: number
  t0: number
  /** Up to 200 detections of the last 24 h, newest first. */
  detections: FireDetection[]
}

/** `/api/entity/storm/{id}`: the storm's full record (tracks, cone, metadata). */
export type StormDetails = StormData

export type EntityDetails = AircraftDetails | QuakeDetails | VesselDetails | FireDetails | StormDetails

const TITLES: Record<Selection['kind'], string> = {
  aircraft: 'Aircraft',
  earthquake: 'Earthquake',
  vessel: 'Ship',
  fire: 'Fire activity',
  storm: 'Tropical cyclone',
  anomaly: 'Unusual activity',
}

export interface QuakeDetails {
  id: string
  lon: number
  lat: number
  mag: number | null
  mag_type: string | null
  depth_km: number | null
  place: string | null
  url: string | null
  t: number
  updated: number | null
}

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const rgb = (c: number[]) => `rgb(${c.join(' ')})`
const coord = (lat: number | null, lon: number | null) =>
  lat == null || lon == null
    ? DASH
    : `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'}  ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'W'}`

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="kv">
      <dt>{k}</dt>
      <dd className="mono">{v}</dd>
    </div>
  )
}

export function DetailsPanel({
  selection,
  live,
  details,
  error,
  nowSec,
  anomalies,
  liveTypes,
  onClose,
}: {
  selection: Selection
  /** The entity's current live row (null once it has left the live view). */
  live: LiveRow | null
  details: EntityDetails | null
  error: string | null
  nowSec: number
  /** Live anomalies (empty during a replay: they are live-only). */
  anomalies: Anomaly[]
  /** liveTypes(): anomalies of other types have durations stopped at the last check. */
  liveTypes: readonly AnomalyType[]
  onClose: () => void
}) {
  return (
    <section className="panel details" aria-label="Details">
      <div className="details-head">
        <h2 className="label">{TITLES[selection.kind]}</h2>
        <button type="button" className="close" onClick={onClose} aria-label="Close details">
          <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true">
            <path d="M2 2l8 8M10 2l-8 8" stroke="currentColor" strokeWidth="1.4" />
          </svg>
        </button>
      </div>
      {selection.kind === 'aircraft' ? (
        <AircraftBody
          id={selection.id}
          live={live}
          details={details as AircraftDetails | null}
          nowSec={nowSec}
          unusual={activeFor(anomalies, 'aircraft', selection.id)}
          liveTypes={liveTypes}
        />
      ) : selection.kind === 'vessel' ? (
        <VesselBody
          id={selection.id}
          live={live}
          details={details as VesselDetails | null}
          nowSec={nowSec}
          unusual={activeFor(anomalies, 'vessel', selection.id)}
          liveTypes={liveTypes}
        />
      ) : selection.kind === 'anomaly' ? (
        <AnomalyBody
          anomaly={anomalies.find((a) => a.id === selection.id) ?? null}
          nowSec={nowSec}
          liveTypes={liveTypes}
        />
      ) : selection.kind === 'fire' ? (
        <FireBody live={live} details={details as FireDetails | null} nowSec={nowSec} />
      ) : selection.kind === 'storm' ? (
        <StormBody id={selection.id} live={live} details={details as StormDetails | null} nowSec={nowSec} />
      ) : (
        <QuakeBody live={live} details={details as QuakeDetails | null} nowSec={nowSec} />
      )}
      {error && !details && <p className="warn small">Details unavailable ({error}).</p>}
    </section>
  )
}

/** The clicked flight's route: undefined while loading, null when unknown. */
function useRoute(callsign: string | null): FlightRoute | null | undefined {
  const key = routeCallsign(callsign)
  const [state, setState] = useState<{ key: string | null; route: FlightRoute | null | undefined }>({ key, route: undefined })
  useEffect(() => {
    if (!key) return
    let live = true
    fetchRoute(key).then((route) => live && setState({ key, route }))
    return () => {
      live = false
    }
  }, [key])
  if (!key) return null
  return state.key === key ? state.route : undefined
}

function RouteEnd({ a, side }: { a: Airport; side: string }) {
  const place = [a.city, a.country].filter(Boolean).join(', ')
  return (
    <div className="route-end" title={`${side}: ${a.name}${place ? ` (${place})` : ''}`}>
      <span className="mono route-code">{a.code}</span>
      <span className="dim small">{a.city ?? a.name}</span>
    </div>
  )
}

function RouteLine({ route, fits }: { route: FlightRoute | null | undefined; fits: boolean }) {
  if (route === undefined) return <p className="dim small route-note">Looking up route…</p>
  if (route === null) return <p className="dim small route-note">Route unknown</p>
  if (!fits)
    return (
      <p className="dim small route-note">
        Route unknown: the listed {route.origin.code}–{route.destination.code} route for this flight number doesn't match where
        the plane is.
      </p>
    )
  return (
    <>
      <div className="route" aria-label={`From ${route.origin.name} to ${route.destination.name}`}>
        <RouteEnd a={route.origin} side="From" />
        <span className="route-arrow" aria-hidden="true">→</span>
        <RouteEnd a={route.destination} side="To" />
      </div>
      <p className="dim small route-note">
        {route.airline ? `${route.airline} · ` : ''}scheduled route via{' '}
        <a href="https://www.adsbdb.com" target="_blank" rel="noreferrer">adsbdb</a>
      </p>
    </>
  )
}

function AircraftBody({
  id,
  live,
  details,
  nowSec,
  unusual,
  liveTypes,
}: {
  id: string
  live: LiveRow | null
  details: AircraftDetails | null
  nowSec: number
  unusual: Anomaly[]
  liveTypes: readonly AnomalyType[]
}) {
  const src = live ?? (details as unknown as LiveRow | null)
  const alt = num(src?.alt_m)
  const ground = src?.on_ground === true
  const callsign = (typeof src?.callsign === 'string' && src.callsign.trim()) || null
  const t = num(src?.t)
  const pts = details?.track.length ?? 0
  const route = useRoute(callsign)
  const lat = num(src?.lat)
  const lon = num(src?.lon)
  const fits = !route || lat == null || lon == null || routeFits(route, { lat, lon, headingDeg: num(src?.heading_deg) })
  return (
    <>
      {unusual.map((a) => (
        <UnusualSection key={a.id} anomaly={a} nowSec={nowSec} live={liveTypes.includes(a.type)} />
      ))}
      <div className="title">
        <span className="swatch" style={{ background: rgb(altitudeColor(ground ? 0 : alt)) }} />
        <span className="mono big">{callsign ?? id.toUpperCase()}</span>
      </div>
      {routeCallsign(callsign) && <RouteLine route={route} fits={fits} />}
      <dl className="kvs">
        <Row k="ICAO 24-bit" v={id.toUpperCase()} />
        <Row k="Registered in" v={icaoCountry(id) ?? DASH} />
        <Row k="Altitude" v={fmtFeet(alt, ground)} />
        <Row k="Ground speed" v={fmtKnots(num(src?.speed_ms))} />
        <Row k="Track" v={fmtHeading(num(src?.heading_deg))} />
        <Row k="Position" v={coord(lat, lon)} />
        <Row k="Last report" v={t == null ? DASH : fmtAgo(nowSec - t)} />
        <Row k="Track, 2 h" v={details ? `${pts} pts` : '…'} />
      </dl>
      {!live && <p className="dim small">No longer in the live view.</p>}
      <a className="ext" href={`https://globe.adsb.fi/?icao=${encodeURIComponent(id)}`} target="_blank" rel="noreferrer">
        Open on adsb.fi ↗
      </a>
    </>
  )
}

/** Open Waters voyage details for the clicked ship: undefined while loading, null when unknown. */
function useVesselInfo(mmsi: string): VesselInfo | null | undefined {
  const [state, setState] = useState<{ mmsi: string; info: VesselInfo | null | undefined }>({ mmsi, info: undefined })
  useEffect(() => {
    let live = true
    fetchVesselInfo(mmsi).then((info) => live && setState({ mmsi, info }))
    return () => {
      live = false
    }
  }, [mmsi])
  return state.mmsi === mmsi ? state.info : undefined
}

/** The UN/LOCODE port table, loaded the first time a ship panel opens. */
function usePorts(): PortTable | null {
  const [table, setTable] = useState<PortTable | null>(null)
  useEffect(() => {
    let live = true
    loadPorts().then((t) => live && setTable(t))
    return () => {
      live = false
    }
  }, [])
  return table
}

const metres = (v: number | null) => (v == null ? null : `${Math.round(v * 10) / 10}`)
function sizeText(length: number | null, beam: number | null): string {
  const l = metres(length)
  const b = metres(beam)
  if (l && b) return `${l} × ${b} m`
  return l ? `${l} m` : DASH
}

function VesselBody({
  id,
  live,
  details,
  nowSec,
  unusual,
  liveTypes,
}: {
  id: string
  live: LiveRow | null
  details: VesselDetails | null
  nowSec: number
  unusual: Anomaly[]
  liveTypes: readonly AnomalyType[]
}) {
  const src = live ?? (details as unknown as LiveRow | null)
  const name = (typeof src?.name === 'string' && src.name.trim()) || null
  const cat = (typeof src?.cat === 'string' ? src.cat : 'other') as VesselCat
  const flag = typeof src?.flag === 'string' ? src.flag : null
  const attrs = details?.attrs ?? {}
  const t = num(src?.t)
  const info = useVesselInfo(id)
  const ports = usePorts()
  const dest = destinationView(info, ports)
  const credit = info?.credit ?? attrs.upstream ?? null
  const color = rgb(vesselColor(cat))
  return (
    <>
      {unusual.map((a) => (
        <UnusualSection key={a.id} anomaly={a} nowSec={nowSec} live={liveTypes.includes(a.type)} />
      ))}
      <div className="title">
        <span className="swatch" style={{ background: color }} />
        <span className="mono big">{name ?? id}</span>
      </div>
      <dl className="kvs">
        <Row k="Destination" v={<span title={dest.title}>{dest.text}</span>} />
        <Row k="MMSI" v={id} />
        <Row
          k="Category"
          v={
            <>
              <span className="swatch inline" style={{ background: color }} />
              {VESSEL_CAT_LABEL[cat] ?? VESSEL_CAT_LABEL.other}
            </>
          }
        />
        <Row k="Flag" v={flagName(flag) ?? DASH} />
        <Row k="Length × beam" v={sizeText(num(attrs.length), num(attrs.beam))} />
        <Row k="Speed" v={fmtKnots(num(src?.speed_ms))} />
        <Row k="Course" v={fmtHeading(num(src?.heading_deg))} />
        <Row k="Status" v={navStatusText(num(attrs.nav_status)) ?? DASH} />
        {info?.callsign && <Row k="Callsign" v={info.callsign} />}
        {info?.imo != null && <Row k="IMO" v={info.imo} />}
        {info?.draught != null && <Row k="Draught" v={`${info.draught} m`} />}
        <Row k="Position" v={coord(num(src?.lat), num(src?.lon))} />
        <Row k="Last report" v={t == null ? DASH : fmtAgo(nowSec - t)} />
        <Row k="Track, 6 h" v={details ? `${details.track.length} pts` : '…'} />
      </dl>
      {!live && <p className="dim small">No longer in the live view.</p>}
      <p className="dim small route-note">
        Ship data:{' '}
        <a href="https://openwaters.io/ais/" target="_blank" rel="noreferrer">
          Open Waters AIS
        </a>
        {credit ? ` · ${credit}` : ''}
      </p>
    </>
  )
}

/** The "Unusual" block at the top of an aircraft or ship panel. */
function UnusualSection({ anomaly, nowSec, live }: { anomaly: Anomaly; nowSec: number; live: boolean }) {
  const caveat = anomalyCaveat(anomaly.type)
  return (
    <div className="unusual-section">
      <p className="unusual-head">
        <i className="udot" style={{ background: anomalyCss(anomaly.type) }} aria-hidden="true" />
        <span className="label">Unusual</span>
      </p>
      <p className="small">{anomalySummary(anomaly, nowSec, live)}</p>
      {caveat && <p className="dim small">{caveat}</p>}
    </div>
  )
}

const PORT_POLL_MS = 60_000
const SPARK_W = 120
const SPARK_H = 28

function AnomalyBody({
  anomaly,
  nowSec,
  liveTypes,
}: {
  anomaly: Anomaly | null
  nowSec: number
  liveTypes: readonly AnomalyType[]
}) {
  const code =
    anomaly?.type === 'port_congestion' && typeof anomaly.details.port === 'string' ? anomaly.details.port : null
  const port = usePoll<PortDetail>(code ? `/api/ports/${encodeURIComponent(code)}` : null, PORT_POLL_MS)
  if (!anomaly || anomaly.ended)
    return (
      <>
        {anomaly && <AnomalyHead anomaly={anomaly} />}
        <p className="dim small">This alert has ended.</p>
      </>
    )
  const caveat = anomalyCaveat(anomaly.type)
  const p = port.data
  const spark = p ? sparkPath(p.history, SPARK_W, SPARK_H) : ''
  return (
    <>
      <AnomalyHead anomaly={anomaly} />
      <p className="small">{anomalySummary(anomaly, nowSec, liveTypes.includes(anomaly.type))}</p>
      <dl className="kvs">
        <Row k="Started" v={utcTime(anomaly.started_at)} />
        <Row k="Last position" v={coord(anomaly.lat, anomaly.lon)} />
        {code && (
          <>
            <Row k="Stopped ships now" v={p?.n ?? DASH} />
            <Row k="Usually" v={p?.baseline == null ? DASH : `about ${Math.round(p.baseline)}`} />
            <Row k="Status" v={p ? portStatusText(p.status) : DASH} />
          </>
        )}
      </dl>
      {code && p && p.stale !== false && <p className="dim small">Counts may be out of date.</p>}
      {code && spark && (
        <svg
          className="spark"
          viewBox={`0 0 ${SPARK_W} ${SPARK_H}`}
          width={SPARK_W}
          height={SPARK_H}
          role="img"
          aria-label="Stopped ships, last 24 hours"
        >
          <path d={spark} fill="none" stroke={anomalyCss(anomaly.type)} strokeWidth="1.5" />
        </svg>
      )}
      {code && spark && <p className="dim small">Stopped ships, last 24 h</p>}
      {caveat && <p className="dim small">{caveat}</p>}
    </>
  )
}

function AnomalyHead({ anomaly }: { anomaly: Anomaly }) {
  return (
    <>
      <div className="title">
        <span className="swatch" style={{ background: anomalyCss(anomaly.type) }} />
        <span className="mono big">{ANOMALY_NAME[anomaly.type]}</span>
      </div>
      <p className="place-line">{anomaly.label}</p>
    </>
  )
}

function QuakeBody({ live, details, nowSec }: { live: LiveRow | null; details: QuakeDetails | null; nowSec: number }) {
  const mag = num(details?.mag ?? live?.mag)
  const depth = num(details?.depth_km ?? live?.depth_km)
  const t = num(details?.t ?? live?.t)
  const place = details?.place ?? (typeof live?.place === 'string' ? live.place : null)
  return (
    <>
      <div className="title">
        <span className="swatch ring" style={{ borderColor: rgb(depthColor(depth)) }} />
        <span className="mono big">
          M{mag == null ? '?' : mag.toFixed(1)}
          {details?.mag_type && <span className="dim small"> {details.mag_type}</span>}
        </span>
      </div>
      <p className="place-line">{place ?? 'Unknown location'}</p>
      <dl className="kvs">
        <Row k="Depth" v={depth == null ? DASH : `${depth.toFixed(1)} km`} />
        <Row k="Time" v={t == null ? DASH : `${new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ')} UTC`} />
        <Row k="Age" v={t == null ? DASH : fmtAgo(nowSec - t)} />
        <Row k="Position" v={coord(num(details?.lat ?? live?.lat), num(details?.lon ?? live?.lon))} />
      </dl>
      {details?.url && (
        <a className="ext" href={details.url} target="_blank" rel="noreferrer">
          USGS event page ↗
        </a>
      )}
    </>
  )
}

function FireBody({ live, details, nowSec }: { live: LiveRow | null; details: FireDetails | null; nowSec: number }) {
  const src = live ?? (details as unknown as LiveRow | null)
  const frp = num(src?.frp)
  const n = num(src?.n)
  const t = num(src?.t)
  const t0 = num(src?.t0)
  return (
    <>
      <div className="title">
        <span className="swatch" style={{ background: rgb(fireColor(frp)) }} />
        <span className="mono big">{n == null ? DASH : `${n} detection${n === 1 ? '' : 's'}`}</span>
      </div>
      <dl className="kvs">
        <Row k="Max FRP" v={frp == null ? DASH : `${frp.toFixed(1)} MW`} />
        <Row k="First seen" v={t0 == null ? DASH : fmtAgo(nowSec - t0)} />
        <Row k="Last seen" v={t == null ? DASH : fmtAgo(nowSec - t)} />
        <Row k="Satellites" v={details ? (fireSatellites(details.detections) ?? DASH) : '…'} />
        <Row k="Position" v={coord(num(src?.lat), num(src?.lon))} />
      </dl>
      {!live && <p className="dim small">No longer in the live view.</p>}
      <p className="dim small">Satellite hotspots; can include gas flares and industrial heat.</p>
      <p className="dim small route-note">
        Fire data:{' '}
        <a href="https://firms.modaps.eosdis.nasa.gov" target="_blank" rel="noreferrer">
          NASA FIRMS
        </a>
      </p>
    </>
  )
}

const utcTime = (t: number | null) => (t == null ? DASH : `${new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ')} UTC`)

function StormBody({ id, live, details, nowSec }: { id: string; live: LiveRow | null; details: StormDetails | null; nowSec: number }) {
  const src = (details as unknown as LiveRow | null) ?? live
  const name = (typeof src?.name === 'string' && src.name.trim()) || id
  const alert = typeof src?.alert === 'string' ? src.alert : null
  const t = num(src?.t)
  const updated = details?.updated ? Date.parse(details.updated) / 1000 : null
  const countries = details?.countries?.length ? details.countries.join(', ') : details ? DASH : '…'
  const color = rgb(stormColor(alert))
  return (
    <>
      <div className="title">
        <span className="swatch" style={{ background: color }} />
        <span className="mono big">{name}</span>
      </div>
      <dl className="kvs">
        <Row
          k="Alert level"
          v={
            <>
              <span className="swatch inline" style={{ background: color }} />
              {alert ?? DASH}
            </>
          }
        />
        <Row k="Max wind" v={fmtWind(num(src?.wind_kmh))} />
        <Row k="Category" v={details ? (details.category ?? DASH) : '…'} />
        <Row k="Countries" v={countries} />
        <Row k="Position" v={coord(num(src?.lat), num(src?.lon))} />
        <Row k="Latest fix" v={t == null ? DASH : `${utcTime(t)} (${fmtAgo(nowSec - t)})`} />
        <Row k="GDACS update" v={updated == null || Number.isNaN(updated) ? DASH : fmtAgo(nowSec - updated)} />
      </dl>
      {details?.ended ? (
        <p className="dim small">No longer an active storm.</p>
      ) : (
        !live && <p className="dim small">No longer in the live view.</p>
      )}
      {details?.url && (
        <a className="ext" href={details.url} target="_blank" rel="noreferrer">
          Full report on GDACS ↗
        </a>
      )}
      <p className="dim small route-note">
        Storm data:{' '}
        <a href="https://www.gdacs.org" target="_blank" rel="noreferrer">
          GDACS
        </a>
      </p>
    </>
  )
}
