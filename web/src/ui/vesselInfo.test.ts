import { afterEach, describe, expect, it, vi } from 'vitest'
import detail from './fixtures/openwaters_vessel_detail.json'
import { fetchVesselInfo, flagName, navStatusText, parseVesselInfo } from './vesselInfo'

/** A ship with a destination and ETA (the recorded fixture has neither). */
const withDestination = {
  type: 'Feature',
  id: 538007561,
  geometry: { type: 'Point', coordinates: [3.95, 51.93] },
  properties: {
    mmsi: 538007561,
    kind: 'vessel',
    name: 'MSC EXAMPLE',
    callsign: ' V7AB3 ',
    imo: 9839131,
    draught: 14.5,
    destination: ' NLRTM ',
    eta: '12-14 01:00',
    source: 'aishub',
  },
  attribution: {
    aishub: 'Open Waters AIS (https://openwaters.io/ais/). AISHub data sharing.',
    station: 'Station ed25519:abc',
  },
}

describe('parseVesselInfo', () => {
  it('reads the recorded Open Waters detail (no destination)', () => {
    expect(parseVesselInfo(detail)).toEqual({
      destination: null,
      eta: null,
      callsign: 'LALJ8',
      imo: 9915935,
      draught: 5.3,
      credit: 'Danish Maritime Authority.',
    })
  })

  it('reads destination and ETA as given (no year) and joins the attribution values', () => {
    expect(parseVesselInfo(withDestination)).toEqual({
      destination: 'NLRTM',
      eta: '12-14 01:00',
      callsign: 'V7AB3',
      imo: 9839131,
      draught: 14.5,
      credit: 'AISHub data sharing. · Station ed25519:abc',
    })
  })

  it('empty strings and zero IMO / draught are unknown', () => {
    const j = structuredClone(withDestination) as { properties: Record<string, unknown>; attribution?: unknown }
    Object.assign(j.properties, { destination: '  ', eta: '', imo: 0, draught: 0, callsign: '' })
    delete j.attribution
    expect(parseVesselInfo(j)).toEqual({ destination: null, eta: null, callsign: null, imo: null, draught: null, credit: null })
  })

  it('returns null for malformed bodies', () => {
    expect(parseVesselInfo(null)).toBeNull()
    expect(parseVesselInfo('nope')).toBeNull()
    expect(parseVesselInfo({ type: 'Feature' })).toBeNull()
  })
})

describe('fetchVesselInfo', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('asks Open Waters once per MMSI and remembers the answer for this page', async () => {
    const f = vi.fn(async (_url: string) => new Response(JSON.stringify(withDestination), { status: 200 }))
    vi.stubGlobal('fetch', f)
    const a = await fetchVesselInfo('538007561')
    const b = await fetchVesselInfo('538007561')
    expect(a?.destination).toBe('NLRTM')
    expect(b).toBe(a)
    expect(f).toHaveBeenCalledTimes(1)
    expect(f.mock.calls[0][0]).toBe('https://ais.openwaters.io/v1/vessels/538007561')
  })

  it('returns null on 404 and remembers it', async () => {
    const f = vi.fn(async () => new Response('{"error":"not found"}', { status: 404 }))
    vi.stubGlobal('fetch', f)
    expect(await fetchVesselInfo('111111111')).toBeNull()
    expect(await fetchVesselInfo('111111111')).toBeNull()
    expect(f).toHaveBeenCalledTimes(1)
  })

  it.each([503, 429])('returns null on %i and retries on the next call', async (status) => {
    const mmsi = `33333333${status % 10}`
    vi.stubGlobal('fetch', vi.fn(async () => new Response('busy', { status })))
    expect(await fetchVesselInfo(mmsi)).toBeNull()
    const f = vi.fn(async () => new Response(JSON.stringify(detail), { status: 200 }))
    vi.stubGlobal('fetch', f)
    expect((await fetchVesselInfo(mmsi))?.callsign).toBe('LALJ8')
    expect(f).toHaveBeenCalledTimes(1)
  })

  it('returns null on a network error and retries on the next call', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
    expect(await fetchVesselInfo('222222222')).toBeNull()
    const f = vi.fn(async () => new Response(JSON.stringify(detail), { status: 200 }))
    vi.stubGlobal('fetch', f)
    expect((await fetchVesselInfo('222222222'))?.callsign).toBe('LALJ8')
    expect(f).toHaveBeenCalledTimes(1)
  })
})

describe('navStatusText', () => {
  it('names the AIS navigational status codes 0-15', () => {
    expect(navStatusText(0)).toBe('Under way using engine')
    expect(navStatusText(1)).toBe('At anchor')
    expect(navStatusText(5)).toBe('Moored')
    expect(navStatusText(7)).toBe('Engaged in fishing')
    expect(navStatusText(8)).toBe('Under way sailing')
    expect(navStatusText(14)).toBe('AIS-SART active')
    expect(navStatusText(15)).toBe('Not defined')
    for (let c = 0; c <= 15; c++) expect(navStatusText(c)).toBeTruthy()
  })

  it('unknown codes are null', () => {
    expect(navStatusText(null)).toBeNull()
    expect(navStatusText(16)).toBeNull()
    expect(navStatusText(-1)).toBeNull()
    expect(navStatusText(Number.NaN)).toBeNull()
  })
})

describe('flagName', () => {
  it('names an ISO country code, else passes it through', () => {
    expect(flagName('NO')).toBe('Norway')
    expect(flagName('pa')).toBe('Panama')
    expect(flagName(null)).toBeNull()
    expect(flagName('')).toBeNull()
    expect(flagName('XX1')).toBe('XX1')
  })
})
