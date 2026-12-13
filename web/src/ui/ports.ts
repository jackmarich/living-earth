/**
 * Port names for AIS destinations. Crews type the destination by hand; many
 * use the UN/LOCODE of the port ("GBHRW", "NL RTM", "BE ANR>NL RTM"). The
 * code list (web/public/ports.json, built by scripts/make_ports.py from
 * UNECE's UN/LOCODE) is fetched once, only when a ship is first clicked.
 */

import { DASH } from './format'
import type { VesselInfo } from './vesselInfo'

export type PortTable = Record<string, string>

export interface Port {
  code: string
  name: string
  /** Country name in English, e.g. "United Kingdom". */
  country: string
}

const CODE = /^[A-Z]{2}[A-Z2-9]{3}$/

/** Candidate UN/LOCODE in a free-text destination, or null. Uses the last leg of "A>B". */
export function locodeOf(destination: string): string | null {
  const legs = destination
    .toUpperCase()
    .split('>')
    .map((s) => s.trim())
    .filter(Boolean)
  const last = legs.at(-1)
  if (!last) return null
  const code = last.replace(/[\s.\-_]/g, '')
  return CODE.test(code) ? code : null
}

let regionNames: Intl.DisplayNames | null = null
function countryName(cc: string): string {
  try {
    regionNames ??= new Intl.DisplayNames(['en'], { type: 'region' })
    return regionNames.of(cc) ?? cc
  } catch {
    return cc
  }
}

/** The port a destination names, if it is a known UN/LOCODE port. */
export function lookupPort(destination: string, table: PortTable): Port | null {
  const code = locodeOf(destination)
  const name = code ? table[code] : undefined
  if (!code || !name) return null
  return { code, name, country: countryName(code.slice(0, 2)) }
}

let tablePromise: Promise<PortTable | null> | null = null

/** Fetch the port table once. On failure resolves null and allows a later retry. */
export function loadPorts(fetchImpl: typeof fetch = fetch): Promise<PortTable | null> {
  tablePromise ??= fetchImpl('/ports.json')
    .then((r) => (r.ok ? (r.json() as Promise<PortTable>) : null))
    .catch(() => null)
    .then((t) => {
      if (!t) tablePromise = null
      return t
    })
  return tablePromise
}

/** Test hook: forget the cached table. */
export function resetPorts(): void {
  tablePromise = null
}

/**
 * "→ Harwich, United Kingdom · 12-14 05:15" (AIS reports only where a ship is
 * going, not where it came from). A destination that is a known port code is
 * shown as the port's name, with the code as typed by the crew in the tooltip.
 */
export function destinationView(
  info: VesselInfo | null | undefined,
  ports: PortTable | null,
): { text: string; title: string } {
  const title = 'As reported by the crew; ETA is UTC'
  if (info === undefined) return { text: '…', title }
  if (!info?.destination) return { text: DASH, title }
  const eta = info.eta ? ` · ${info.eta}` : ''
  const port = ports ? lookupPort(info.destination, ports) : null
  if (!port) return { text: `→ ${info.destination}${eta}`, title }
  return {
    text: `→ ${port.name}, ${port.country}${eta}`,
    title: `Reported as ${info.destination} (UN/LOCODE). ${title}`,
  }
}
