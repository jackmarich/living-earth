import { afterEach, describe, expect, it, vi } from 'vitest'
import { destinationView, loadPorts, locodeOf, lookupPort, resetPorts } from './ports'

const TABLE = {
  GBHRW: 'Harwich',
  NLRTM: 'Rotterdam',
  BEANR: 'Antwerpen',
  US2CX: 'Somewhere',
}

describe('locodeOf', () => {
  it.each([
    ['GBHRW', 'GBHRW'],
    ['gb hrw', 'GBHRW'],
    ['NL-RTM', 'NLRTM'],
    ['BE ANR>NL RTM', 'NLRTM'],
    ['BEANR > ', 'BEANR'],
    ['US 2CX', 'US2CX'],
  ])('%s -> %s', (raw, code) => expect(locodeOf(raw)).toBe(code))

  it.each(['ROTTERDAM', 'FOR ORDERS', '', '>', 'GB1RW', 'GBHR'])('%s -> null', (raw) =>
    expect(locodeOf(raw)).toBeNull(),
  )
})

describe('lookupPort', () => {
  it('names a known port with its country', () => {
    expect(lookupPort('GB HRW', TABLE)).toEqual({
      code: 'GBHRW',
      name: 'Harwich',
      country: 'United Kingdom',
    })
  })
  it('returns null for a code-shaped word that is not a port', () => {
    expect(lookupPort('SPAIN', TABLE)).toBeNull()
    expect(lookupPort('HOUSTON', TABLE)).toBeNull()
  })
})

describe('loadPorts', () => {
  afterEach(() => resetPorts())

  it('fetches once and caches', async () => {
    const f = vi.fn(async () => new Response(JSON.stringify(TABLE)))
    expect(await loadPorts(f)).toEqual(TABLE)
    expect(await loadPorts(f)).toEqual(TABLE)
    expect(f).toHaveBeenCalledTimes(1)
  })

  it('retries after a failure', async () => {
    const f = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('no', { status: 503 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(TABLE)))
    expect(await loadPorts(f)).toBeNull()
    expect(await loadPorts(f)).toEqual(TABLE)
  })
})

describe('destinationView', () => {
  const info = (destination: string | null, eta: string | null = null) =>
    ({ destination, eta }) as unknown as Parameters<typeof destinationView>[0]

  it('names a known port, with ETA, keeping the raw code in the tooltip', () => {
    const v = destinationView(info('GBHRW', '12-14 05:15'), TABLE)
    expect(v.text).toBe('→ Harwich, United Kingdom · 12-14 05:15')
    expect(v.title).toContain('Reported as GBHRW')
  })
  it('falls back to the raw text when the code is unknown or the table is not loaded', () => {
    expect(destinationView(info('FOR ORDERS'), TABLE).text).toBe('→ FOR ORDERS')
    expect(destinationView(info('GBHRW'), null).text).toBe('→ GBHRW')
  })
  it('shows loading and missing states', () => {
    expect(destinationView(undefined, TABLE).text).toBe('…')
    expect(destinationView(info(null), TABLE).text).toBe('—')
  })
})
