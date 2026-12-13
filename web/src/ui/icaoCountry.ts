/**
 * State of registry from an ICAO 24-bit aircraft address.
 *
 * Source: ICAO Annex 10 (Aeronautical Telecommunications), Volume III, Part I,
 * Chapter 9, Appendix: "Allocation of aircraft addresses to States" (Table 9-1).
 * Every block below was cross-checked against the copy of that table in
 * tar1090 (github.com/wiedehopf/tar1090, html/flags.js), which is generated
 * from the Second Edition, July 2007, with amendments through 88-A.
 *
 * Deliberately partial: only the large, well-known State blocks are listed.
 * Anything else returns null rather than a guess. A State's block also covers
 * its territories (e.g. some UK overseas territories register inside the UK
 * block), so this names the State the address was allocated to.
 */
const BLOCKS: [start: number, end: number, country: string][] = [
  [0x008000, 0x00ffff, 'South Africa'],
  [0x0d0000, 0x0d7fff, 'Mexico'],
  [0x100000, 0x1fffff, 'Russia'],
  [0x300000, 0x33ffff, 'Italy'],
  [0x340000, 0x37ffff, 'Spain'],
  [0x380000, 0x3bffff, 'France'],
  [0x3c0000, 0x3fffff, 'Germany'],
  [0x400000, 0x43ffff, 'United Kingdom'],
  [0x440000, 0x447fff, 'Austria'],
  [0x448000, 0x44ffff, 'Belgium'],
  [0x458000, 0x45ffff, 'Denmark'],
  [0x460000, 0x467fff, 'Finland'],
  [0x478000, 0x47ffff, 'Norway'],
  [0x480000, 0x487fff, 'Netherlands'],
  [0x488000, 0x48ffff, 'Poland'],
  [0x490000, 0x497fff, 'Portugal'],
  [0x4a8000, 0x4affff, 'Sweden'],
  [0x4b0000, 0x4b7fff, 'Switzerland'],
  [0x4b8000, 0x4bffff, 'Turkey'],
  [0x4ca000, 0x4cafff, 'Ireland'],
  [0x718000, 0x71ffff, 'South Korea'],
  [0x738000, 0x73ffff, 'Israel'],
  [0x768000, 0x76ffff, 'Singapore'],
  [0x780000, 0x7bffff, 'China'],
  [0x7c0000, 0x7fffff, 'Australia'],
  [0x800000, 0x83ffff, 'India'],
  [0x840000, 0x87ffff, 'Japan'],
  [0x896000, 0x896fff, 'United Arab Emirates'],
  [0xa00000, 0xafffff, 'United States'],
  [0xc00000, 0xc3ffff, 'Canada'],
  [0xc80000, 0xc87fff, 'New Zealand'],
  [0xe40000, 0xe7ffff, 'Brazil'],
]

/**
 * Country for a 6-hex-digit ICAO address, or null when it is unknown,
 * unallocated in this table, or not an ICAO address at all (adsb.fi marks
 * TIS-B and other non-ICAO ids with a leading `~`).
 */
export function icaoCountry(id: string): string | null {
  if (!/^[0-9a-f]{6}$/i.test(id)) return null
  const a = Number.parseInt(id, 16)
  for (const [start, end, country] of BLOCKS) if (a >= start && a <= end) return country
  return null
}
