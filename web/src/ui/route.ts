/**
 * Scheduled route (origin -> destination) for a flight, looked up by callsign
 * on adsbdb (https://www.adsbdb.com). The browser asks adsbdb directly, only
 * when a plane is clicked, and keeps answers in memory for this page only:
 * adsbdb's route data may not be copied into other databases, so the server
 * never stores it. Routes are keyed by callsign and can be wrong or stale.
 */

export interface Airport {
  /** IATA code, or ICAO when there is none. */
  code: string
  city: string | null
  name: string
  country: string | null
  lat: number | null
  lon: number | null
}

export interface FlightRoute {
  airline: string | null
  origin: Airport
  destination: Airport
}

const API = 'https://api.adsbdb.com/v0/callsign/'
const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
const fin = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null)

function airport(a: unknown): Airport | null {
  if (!a || typeof a !== 'object') return null
  const r = a as Record<string, unknown>
  const code = str(r.iata_code) ?? str(r.icao_code)
  const name = str(r.name)
  if (!code || !name) return null
  return { code, city: str(r.municipality), name, country: str(r.country_name), lat: fin(r.latitude), lon: fin(r.longitude) }
}

/** The route in an adsbdb /callsign response, or null if it has none. */
export function parseRoute(body: unknown): FlightRoute | null {
  const fr = (body as { response?: { flightroute?: Record<string, unknown> } } | null)?.response?.flightroute
  if (!fr || typeof fr !== 'object') return null
  const origin = airport(fr.origin)
  const destination = airport(fr.destination)
  if (!origin || !destination) return null
  const airline = str((fr.airline as Record<string, unknown> | null)?.name)
  return { airline, origin, destination }
}

/** A callsign worth looking up (letters/digits only), uppercased, else null. */
export function routeCallsign(callsign: string | null | undefined): string | null {
  const c = callsign?.trim().toUpperCase()
  return c && /^[A-Z0-9]{2,8}$/.test(c) ? c : null
}

const cache = new Map<string, Promise<FlightRoute | null>>()

/** Look up a callsign's route; null when unknown or unreachable. */
export function fetchRoute(callsign: string): Promise<FlightRoute | null> {
  const hit = cache.get(callsign)
  if (hit) return hit
  const p = fetch(API + encodeURIComponent(callsign))
    .then(async (res) => (res.ok ? parseRoute(await res.json()) : null))
    .catch(() => {
      cache.delete(callsign) // network failure: allow a retry on the next click
      return null
    })
  cache.set(callsign, p)
  return p
}

const R_KM = 6371
const RAD = Math.PI / 180
/** Off-route allowance: this much, or this share of the route length if more. */
const MAX_OFF_KM = 300
const MAX_OFF_SHARE = 0.2
/** Near an airport, planes hold, climb out and line up: skip the heading check. */
const NEAR_AIRPORT_KM = 300

/** Great-circle distance (radians) and initial bearing (radians) from a to b. */
function legTo(lat1: number, lon1: number, lat2: number, lon2: number): { d: number; brg: number } {
  const [p1, p2, dl] = [lat1 * RAD, lat2 * RAD, (lon2 - lon1) * RAD]
  const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2
  const d = 2 * Math.asin(Math.min(1, Math.sqrt(a)))
  const brg = Math.atan2(Math.sin(dl) * Math.cos(p2), Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl))
  return { d, brg }
}

/**
 * Whether a plane at `pos` plausibly flies `route`. adsbdb matches routes by
 * callsign, and callsigns get reused (charters, ferry flights), so a listed
 * route can belong to another flight. A fit needs the plane near the great
 * circle between the airports, not far beyond either end, and (away from the
 * airports, when the heading is known) pointing within 90° of the
 * destination. Without airport coordinates the route cannot be checked and is
 * accepted.
 */
export function routeFits(route: FlightRoute, pos: { lat: number; lon: number; headingDeg: number | null }): boolean {
  const { origin: o, destination: t } = route
  if (o.lat == null || o.lon == null || t.lat == null || t.lon == null) return true
  const leg = legTo(o.lat, o.lon, t.lat, t.lon)
  const fromO = legTo(o.lat, o.lon, pos.lat, pos.lon)
  const toT = legTo(pos.lat, pos.lon, t.lat, t.lon)
  const xt = Math.asin(Math.sin(fromO.d) * Math.sin(fromO.brg - leg.brg))
  const along = Math.acos(Math.max(-1, Math.min(1, Math.cos(fromO.d) / Math.cos(xt)))) * Math.sign(Math.cos(fromO.brg - leg.brg) || 1)
  const lengthKm = leg.d * R_KM
  const allowKm = Math.max(MAX_OFF_KM, MAX_OFF_SHARE * lengthKm)
  if (Math.abs(xt) * R_KM > allowKm) return false
  if (along * R_KM < -allowKm || along * R_KM > lengthKm + allowKm) return false
  const nearAirport = fromO.d * R_KM < NEAR_AIRPORT_KM || toT.d * R_KM < NEAR_AIRPORT_KM
  if (pos.headingDeg == null || nearAirport) return true
  const diff = Math.abs((((pos.headingDeg - toT.brg / RAD) % 360) + 540) % 360 - 180)
  return diff <= 90
}
