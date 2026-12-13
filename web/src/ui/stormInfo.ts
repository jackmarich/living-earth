/** Helpers for the storm layer row and details panel. */
import { DASH, fmtCount } from './format'

/** Shown in the layer row when the storm layer is on and nothing is active (the usual case). */
export const STORM_EMPTY_TEXT = 'No active tropical cyclones'

/** Max sustained wind in km/h and knots, e.g. "296 km/h · 160 kt". */
export function fmtWind(kmh: number | null | undefined): string {
  if (kmh == null || !Number.isFinite(kmh)) return DASH
  return `${Math.round(kmh)} km/h · ${Math.round(kmh / 1.852)} kt`
}

/** The count cell of the layer row: "off", "none" or the number of storms. */
export function stormCountText(on: boolean, n: number): string {
  if (!on) return 'off'
  return n === 0 ? 'none' : fmtCount(n)
}
