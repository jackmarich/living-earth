import { useEffect, useState, type ReactNode } from 'react'
import type { LiveRow } from '../live/protocol'
import { altitudeColor, depthColor } from '../layers/colors'
import { DASH, fmtAgo, fmtFeet, fmtHeading, fmtKnots } from './format'
import { icaoCountry } from './icaoCountry'
import { fetchRoute, routeCallsign, routeFits, type Airport, type FlightRoute } from './route'

export type Selection = { kind: 'aircraft' | 'earthquake'; id: string }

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
  onClose,
}: {
  selection: Selection
  /** The entity's current live row (null once it has left the live view). */
  live: LiveRow | null
  details: AircraftDetails | QuakeDetails | null
  error: string | null
  nowSec: number
  onClose: () => void
}) {
  return (
    <section className="panel details" aria-label="Details">
      <div className="details-head">
        <h2 className="label">{selection.kind === 'aircraft' ? 'Aircraft' : 'Earthquake'}</h2>
        <button type="button" className="close" onClick={onClose} aria-label="Close details">
          <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true">
            <path d="M2 2l8 8M10 2l-8 8" stroke="currentColor" strokeWidth="1.4" />
          </svg>
        </button>
      </div>
      {selection.kind === 'aircraft' ? (
        <AircraftBody id={selection.id} live={live} details={details as AircraftDetails | null} nowSec={nowSec} />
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
}: {
  id: string
  live: LiveRow | null
  details: AircraftDetails | null
  nowSec: number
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
