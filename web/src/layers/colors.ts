/**
 * Data colors and sizes. Ramps are defined by a few sRGB stops and
 * interpolated in OKLab, so lightness and hue change evenly between stops
 * (no muddy midpoints, no sudden bands).
 *
 * Aircraft (altitude): warm amber near the ground through yellow and mint to
 * sky blue and periwinkle at cruise. Quakes (depth): crimson at the surface
 * through magenta to deep violet. The two families never share a hue, so a
 * ring and a plane are never confused even where they overlap.
 */

export type RGB = [number, number, number]

/** Ground / unknown altitude: dim slate, reads as "parked", not as data. */
export const GROUND_COLOR: RGB = [96, 106, 122]

type Stop = [value: number, color: RGB]

const ALTITUDE_STOPS: Stop[] = [
  [0, [255, 168, 64]], // amber
  [3000, [246, 222, 96]], // warm yellow
  [6500, [122, 230, 160]], // mint
  [9500, [70, 200, 240]], // sky
  [12200, [120, 140, 255]], // periwinkle (40,000 ft)
]

const DEPTH_STOPS: Stop[] = [
  [0, [255, 56, 88]], // crimson (shallow, felt most)
  [70, [255, 64, 176]], // magenta
  [300, [184, 84, 255]], // violet
  [700, [116, 52, 230]], // deep indigo-violet
]

// --- OKLab (Björn Ottosson) ------------------------------------------------

type Lab = [number, number, number]

const toLinear = (c: number) => {
  const x = c / 255
  return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4
}
const fromLinear = (x: number) => {
  const c = x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055
  return Math.round(Math.min(1, Math.max(0, c)) * 255)
}

function rgbToOklab([r8, g8, b8]: RGB): Lab {
  const r = toLinear(r8)
  const g = toLinear(g8)
  const b = toLinear(b8)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ]
}

function oklabToRgb([L, A, B]: Lab): RGB {
  const l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3
  const m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3
  const s = (L - 0.0894841775 * A - 1.291485548 * B) ** 3
  return [
    fromLinear(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    fromLinear(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    fromLinear(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s),
  ]
}

/** Precomputed lookup table: `steps` colors evenly spaced over the stops' range. */
function ramp(stops: Stop[], steps = 256): { lo: number; hi: number; table: RGB[] } {
  const lab = stops.map(([v, c]) => [v, rgbToOklab(c)] as const)
  const lo = stops[0][0]
  const hi = stops[stops.length - 1][0]
  const table: RGB[] = []
  for (let i = 0; i < steps; i++) {
    const v = lo + ((hi - lo) * i) / (steps - 1)
    let k = 0
    while (k < lab.length - 2 && v > lab[k + 1][0]) k++
    const [v0, c0] = lab[k]
    const [v1, c1] = lab[k + 1]
    const t = Math.min(1, Math.max(0, (v - v0) / (v1 - v0)))
    table.push(oklabToRgb([c0[0] + (c1[0] - c0[0]) * t, c0[1] + (c1[1] - c0[1]) * t, c0[2] + (c1[2] - c0[2]) * t]))
  }
  return { lo, hi, table }
}

function sample(r: ReturnType<typeof ramp>, v: number): RGB {
  const t = Math.min(1, Math.max(0, (v - r.lo) / (r.hi - r.lo)))
  return r.table[Math.round(t * (r.table.length - 1))]
}

const ALT = ramp(ALTITUDE_STOPS)
const DEPTH = ramp(DEPTH_STOPS)

/** Ramp stops as CSS colors, for legends. */
export const ALTITUDE_LEGEND = ALTITUDE_STOPS.map(([v, c]) => [v, `rgb(${c.join(' ')})`] as const)
export const DEPTH_LEGEND = DEPTH_STOPS.map(([v, c]) => [v, `rgb(${c.join(' ')})`] as const)

/** Altitude (m) to color. Ground (<= 0), null and NaN get the dim neutral. */
export function altitudeColor(altM: number | null): RGB {
  if (altM == null || !(altM > 0)) return GROUND_COLOR
  return sample(ALT, altM)
}

/** Quake depth (km) to color. Unknown depth is drawn as shallow (the common case). */
export function depthColor(depthKm: number | null): RGB {
  return sample(DEPTH, depthKm == null || !Number.isFinite(depthKm) ? 0 : depthKm)
}

export const MAG_MIN_RADIUS_PX = 2.5
export const MAG_MAX_RADIUS_PX = 60

/**
 * Ring radius (px) for a magnitude. Exponential, like the energy: each unit
 * of magnitude is 1.42x the radius (2x the area). Null and <= 0 are smallest.
 */
export function magRadiusPx(mag: number | null): number {
  const m = mag == null || !Number.isFinite(mag) ? 0 : Math.max(0, mag)
  return Math.min(MAG_MAX_RADIUS_PX, MAG_MIN_RADIUS_PX * 1.42 ** m)
}

const HOUR = 3600
const DAY = 24 * HOUR

/** Quake opacity by age (s): full for 1 h, then linear to 30% at 24 h. Unknown age = oldest. */
export function quakeOpacity(ageSec: number): number {
  if (!Number.isFinite(ageSec)) return 0.3
  if (ageSec < HOUR) return 1
  return 1 - 0.7 * Math.min(1, (ageSec - HOUR) / (DAY - HOUR))
}

/** Quakes younger than this pulse. */
export const PULSE_MAX_AGE_SEC = HOUR

// --- ships -------------------------------------------------------------------

/** Ship categories as sent by the API (`shared/ais.py` `ship_category`). */
export const VESSEL_CATS = ['cargo', 'tanker', 'passenger', 'fishing', 'tug', 'pleasure', 'highspeed', 'other'] as const
export type VesselCat = (typeof VESSEL_CATS)[number]

const SHIP_GREY: RGB = [150, 160, 174]
const VESSEL_COLORS: Record<VesselCat, RGB> = {
  cargo: [88, 214, 120], // green
  tanker: [255, 108, 60], // red-orange
  passenger: [72, 150, 255], // blue
  fishing: [246, 212, 64], // yellow
  tug: SHIP_GREY,
  pleasure: [184, 116, 255], // violet
  highspeed: [56, 226, 238], // cyan
  other: SHIP_GREY,
}

/** Ship category to color. Unknown / missing categories are "other" (grey). */
export function vesselColor(cat: string | null | undefined): RGB {
  return VESSEL_COLORS[(cat ?? 'other') as VesselCat] ?? VESSEL_COLORS.other
}

/** Category labels for the UI. */
export const VESSEL_CAT_LABEL: Record<VesselCat, string> = {
  cargo: 'Cargo',
  tanker: 'Tanker',
  passenger: 'Passenger',
  fishing: 'Fishing',
  tug: 'Tug',
  pleasure: 'Pleasure',
  highspeed: 'High-speed',
  other: 'Other',
}

/** Legend entries (tug and other share the grey, so one entry). */
export const VESSEL_LEGEND: { cats: VesselCat[]; label: string; css: string }[] = [
  ...(['cargo', 'tanker', 'passenger', 'fishing', 'pleasure', 'highspeed'] as const).map((c) => ({
    cats: [c] as VesselCat[],
    label: VESSEL_CAT_LABEL[c],
    css: `rgb(${VESSEL_COLORS[c].join(' ')})`,
  })),
  { cats: ['tug', 'other'], label: 'Tug / other', css: `rgb(${SHIP_GREY.join(' ')})` },
]

// --- fires ---------------------------------------------------------------------

/** FRP (MW, max of the cell) on a log scale: 1, 10, 100, 1000 MW. */
const FIRE_STOPS_MW: [mw: number, color: RGB][] = [
  [1, [255, 224, 72]], // yellow
  [10, [255, 140, 32]], // orange
  [100, [230, 40, 30]], // red
  [1000, [255, 246, 228]], // white-hot
]
const FIRE = ramp(FIRE_STOPS_MW.map(([mw, c]) => [Math.log10(mw), c] as Stop))

/** Legend stops in MW (place them on a log axis). */
export const FIRE_LEGEND = FIRE_STOPS_MW.map(([v, c]) => [v, `rgb(${c.join(' ')})`] as const)

/** Max FRP (MW) to color. Unknown FRP is drawn as the coolest color. */
export function fireColor(frpMw: number | null): RGB {
  const v = frpMw == null || !Number.isFinite(frpMw) || frpMw <= 0 ? 0 : Math.log10(frpMw)
  return sample(FIRE, v)
}

export const FIRE_MIN_RADIUS_M = 1500
/** Under half a 0.1° cell (~11 km), so neighbouring cells stay apart when zoomed in. */
export const FIRE_MAX_RADIUS_M = 5000

/** Cell radius (m) from its detection count: 1.5 km for one, +600 m per doubling, at most 5 km. */
export function fireRadiusM(n: number | null): number {
  const k = n == null || !Number.isFinite(n) ? 1 : Math.max(1, n)
  return Math.min(FIRE_MAX_RADIUS_M, FIRE_MIN_RADIUS_M + 600 * Math.log2(k))
}

/** Cell opacity from the age (s) of its newest detection: 1 at 0 h, linear to 0.25 at 24 h. */
export function fireOpacity(ageSec: number): number {
  if (!Number.isFinite(ageSec)) return 0.25
  return 1 - 0.75 * Math.min(1, Math.max(0, ageSec) / DAY)
}

// --- storms --------------------------------------------------------------------

/** GDACS alert levels, as sent by the API. */
export const STORM_ALERTS = ['Green', 'Orange', 'Red'] as const
export type StormAlert = (typeof STORM_ALERTS)[number]

const STORM_COLORS: Record<StormAlert, RGB> = {
  Green: [92, 224, 150],
  Orange: [255, 166, 52],
  Red: [255, 70, 84],
}
/** No alert level known: a pale cyan that reads as "weather", not as a level. */
const STORM_UNKNOWN: RGB = [190, 214, 235]

/** GDACS alert level to color. */
export function stormColor(alert: string | null | undefined): RGB {
  return STORM_COLORS[alert as StormAlert] ?? STORM_UNKNOWN
}

export const STORM_LEGEND = STORM_ALERTS.map((a) => ({ alert: a, label: `${a} alert`, css: `rgb(${STORM_COLORS[a].join(' ')})` }))
