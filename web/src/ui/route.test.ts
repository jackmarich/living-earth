import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchRoute, parseRoute, routeCallsign, routeFits } from './route'

const ok = {
  response: {
    flightroute: {
      callsign: 'APZ131',
      airline: { name: 'Air Premia' },
      origin: { iata_code: 'ICN', icao_code: 'RKSI', municipality: 'Seoul', name: 'Incheon International Airport', country_name: 'South Korea' },
      destination: { iata_code: 'EWR', icao_code: 'KEWR', municipality: 'New York', name: 'Newark Liberty International Airport', country_name: 'United States' },
    },
  },
}

describe('parseRoute', () => {
  it('reads airline, origin and destination', () => {
    expect(parseRoute(ok)).toEqual({
      airline: 'Air Premia',
      origin: { code: 'ICN', city: 'Seoul', name: 'Incheon International Airport', country: 'South Korea', lat: null, lon: null },
      destination: { code: 'EWR', city: 'New York', name: 'Newark Liberty International Airport', country: 'United States', lat: null, lon: null },
    })
  })

  it('falls back to the ICAO code when there is no IATA code', () => {
    const j = structuredClone(ok)
    ;(j.response.flightroute.origin as Record<string, unknown>).iata_code = null
    expect(parseRoute(j)?.origin.code).toBe('RKSI')
  })

  it('returns null for unknown callsigns and malformed bodies', () => {
    expect(parseRoute({ response: 'unknown callsign' })).toBeNull()
    expect(parseRoute(null)).toBeNull()
    expect(parseRoute({ response: { flightroute: { origin: {} } } })).toBeNull()
  })
})

describe('routeCallsign', () => {
  it('trims and uppercases airline-style callsigns', () => {
    expect(routeCallsign(' apz131 ')).toBe('APZ131')
  })
  it('rejects empty or odd callsigns (no lookup)', () => {
    expect(routeCallsign(null)).toBeNull()
    expect(routeCallsign('   ')).toBeNull()
    expect(routeCallsign('AB/12')).toBeNull()
  })
})

describe('fetchRoute', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('asks adsbdb once per callsign and remembers the answer for this page', async () => {
    const f = vi.fn(async (_url: string) => new Response(JSON.stringify(ok), { status: 200 }))
    vi.stubGlobal('fetch', f)
    const a = await fetchRoute('APZ131')
    const b = await fetchRoute('APZ131')
    expect(a?.destination.code).toBe('EWR')
    expect(b).toBe(a)
    expect(f).toHaveBeenCalledTimes(1)
    expect(f.mock.calls[0][0]).toBe('https://api.adsbdb.com/v0/callsign/APZ131')
  })

  it('returns null on 404 and on network errors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"response":"unknown callsign"}', { status: 404 })))
    expect(await fetchRoute('NOPE404')).toBeNull()
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
    expect(await fetchRoute('OFF1')).toBeNull()
  })
})

describe('routeFits', () => {
  // ICN (37.47, 126.45) -> EWR (40.69, -74.17): great circle passes near Alaska.
  const icnEwr = parseRoute({
    response: {
      flightroute: {
        origin: { iata_code: 'ICN', name: 'Incheon', latitude: 37.4691, longitude: 126.451 },
        destination: { iata_code: 'EWR', name: 'Newark', latitude: 40.6925, longitude: -74.1687 },
      },
    },
  })!
  // PDX (45.59, -122.60) -> FAI (64.82, -147.86)
  const pdxFai = parseRoute({
    response: {
      flightroute: {
        origin: { iata_code: 'PDX', name: 'Portland', latitude: 45.5887, longitude: -122.598 },
        destination: { iata_code: 'FAI', name: 'Fairbanks', latitude: 64.8151, longitude: -147.856 },
      },
    },
  })!

  it('accepts a plane on the great circle heading for the destination', () => {
    expect(routeFits(icnEwr, { lat: 57.34, lon: -142.6, headingDeg: 102 })).toBe(true)
  })

  it('rejects a plane far off the route (callsign reused for another flight)', () => {
    expect(routeFits(pdxFai, { lat: 39.39, lon: -86.54, headingDeg: 281 })).toBe(false)
  })

  it('rejects a plane on the line but flying away from the destination', () => {
    expect(routeFits(icnEwr, { lat: 57.34, lon: -142.6, headingDeg: 282 })).toBe(false)
  })

  it('ignores heading near the airports (holding, approach) and when unknown', () => {
    expect(routeFits(icnEwr, { lat: 40.6, lon: -74.4, headingDeg: 270 })).toBe(true)
    expect(routeFits(icnEwr, { lat: 57.34, lon: -142.6, headingDeg: null })).toBe(true)
  })

  it('accepts when airport coordinates are missing (cannot check)', () => {
    const r = parseRoute(ok)!
    expect(routeFits(r, { lat: 0, lon: 0, headingDeg: 0 })).toBe(true)
  })
})
