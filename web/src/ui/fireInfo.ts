/** Helpers for the fire details panel. */

/** One detection from `/api/entity/fire/{cell}`: [lon, lat, epochSec, frpMW, satellite, confidence]. */
export type FireDetection = [number, number, number, number | null, string | null, string | null]

/** FIRMS satellite codes to names. */
const SATELLITES: Record<string, string> = { N20: 'NOAA-20', N21: 'NOAA-21', N: 'Suomi NPP' }

/** The satellites behind a cell's detections, by name, in a stable order; null when none are listed. */
export function fireSatellites(dets: FireDetection[] | undefined): string | null {
  const codes = [...new Set((dets ?? []).map((d) => d[4]).filter((s): s is string => !!s))].sort()
  return codes.length ? codes.map((c) => SATELLITES[c] ?? c).join(', ') : null
}
