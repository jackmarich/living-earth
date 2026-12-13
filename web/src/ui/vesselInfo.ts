/**
 * Voyage details for a clicked ship (destination, ETA, callsign, IMO, draught
 * and the upstream data credit), fetched by the browser straight from Open
 * Waters AIS (https://openwaters.io/ais/). The server never proxies or stores
 * these; answers are kept in memory for this page only (Open Waters allows
 * 120 detail requests per minute per viewer).
 */

export interface VesselInfo {
  /** Free text the crew typed (often a UN/LOCODE like "NLRTM"). */
  destination: string | null
  /** As reported ("12-14 01:00", UTC, no year). */
  eta: string | null
  callsign: string | null
  imo: number | null
  /** Metres. */
  draught: number | null
  /** Upstream data credit(s), joined; null when none. */
  credit: string | null
}

const API = 'https://ais.openwaters.io/v1/vessels/'
const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
const pos = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : null)

/**
 * Open Waters prefixes every credit with its own name and URL; the panel
 * already says "Ship data: Open Waters AIS", so only the upstream part is kept.
 */
const OPEN_WATERS_PREFIX = /^Open Waters AIS(?:\s*\([^)]*\))?\.?\s*/i

/** The `attribution` object's values (Open Waters prefix removed), joined with " · ". */
function credit(attribution: unknown): string | null {
  if (!attribution || typeof attribution !== 'object') return null
  const parts = Object.values(attribution as Record<string, unknown>)
    .map((v) => str(v)?.replace(OPEN_WATERS_PREFIX, '').trim())
    .filter((v): v is string => Boolean(v))
  return parts.length ? parts.join(' · ') : null
}

/** The details in an Open Waters `/v1/vessels/{mmsi}` Feature, or null if malformed. */
export function parseVesselInfo(body: unknown): VesselInfo | null {
  if (!body || typeof body !== 'object') return null
  const b = body as { properties?: unknown; attribution?: unknown }
  if (!b.properties || typeof b.properties !== 'object') return null
  const p = b.properties as Record<string, unknown>
  return {
    destination: str(p.destination),
    eta: str(p.eta),
    callsign: str(p.callsign),
    imo: pos(p.imo),
    draught: pos(p.draught),
    credit: credit(b.attribution),
  }
}

const cache = new Map<string, Promise<VesselInfo | null>>()

/**
 * Look up a ship by MMSI; null when unknown (404) or unreachable. Only answers
 * and 404s are remembered: a network failure or any other status (429, 5xx)
 * leaves no cache entry, so the next click asks again.
 */
export function fetchVesselInfo(mmsi: string): Promise<VesselInfo | null> {
  const hit = cache.get(mmsi)
  if (hit) return hit
  const forget = () => {
    if (cache.get(mmsi) === p) cache.delete(mmsi)
    return null
  }
  const p: Promise<VesselInfo | null> = fetch(API + encodeURIComponent(mmsi))
    .then(async (res) => {
      if (res.ok) return parseVesselInfo(await res.json())
      return res.status === 404 ? null : forget()
    })
    .catch(forget)
  cache.set(mmsi, p)
  return p
}

/** AIS navigational status (ITU-R M.1371, message 1-3 field), codes 0-15. */
const NAV_STATUS = [
  'Under way using engine',
  'At anchor',
  'Not under command',
  'Restricted manoeuvrability',
  'Constrained by her draught',
  'Moored',
  'Aground',
  'Engaged in fishing',
  'Under way sailing',
  'Reserved (HSC)',
  'Reserved (WIG)',
  'Towing astern',
  'Pushing ahead / towing alongside',
  'Reserved',
  'AIS-SART active',
  'Not defined',
]

export function navStatusText(code: number | null | undefined): string | null {
  if (code == null || !Number.isInteger(code)) return null
  return NAV_STATUS[code] ?? null
}

const regionNames = new Intl.DisplayNames(['en'], { type: 'region' })

/** Country name for an ISO 3166 alpha-2 flag code; other strings pass through. */
export function flagName(code: string | null | undefined): string | null {
  const c = code?.trim().toUpperCase()
  if (!c) return null
  if (!/^[A-Z]{2}$/.test(c)) return c
  try {
    return regionNames.of(c) ?? c
  } catch {
    return c
  }
}
