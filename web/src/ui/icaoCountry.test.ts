import { describe, expect, it } from 'vitest'
import { icaoCountry } from './icaoCountry'

describe('icaoCountry', () => {
  it.each([
    ['a00000', 'United States'],
    ['abcdef', 'United States'],
    ['AFFFFF', 'United States'],
    ['400000', 'United Kingdom'],
    ['43ffff', 'United Kingdom'],
    ['3c0000', 'Germany'],
    ['3fffff', 'Germany'],
    ['380000', 'France'],
    ['3bffff', 'France'],
  ])('%s -> %s', (hex, country) => {
    expect(icaoCountry(hex)).toBe(country)
  })

  it('block edges do not leak into neighbours', () => {
    expect(icaoCountry('b00000')).toBeNull() // just past the US block
    expect(icaoCountry('9fffff')).toBeNull()
  })

  it.each(['000001', 'f00000', 'ffffff'])('unallocated / unknown %s -> null', (hex) => {
    expect(icaoCountry(hex)).toBeNull()
  })

  it.each(['~a1b2c3', '~400000', '', 'zzzzzz', 'a0000', 'a000000'])('non-ICAO or malformed %j -> null', (id) => {
    expect(icaoCountry(id)).toBeNull()
  })
})
