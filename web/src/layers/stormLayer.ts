/**
 * Tropical cyclones (GDACS): a spiral glyph at each storm's latest fix, colored
 * by GDACS alert level, over its uncertainty cone (translucent polygon), its
 * past track (solid) and forecast track (dashed, dimmer).
 *
 * Marker positions come from the live store (the WebSocket rows); tracks and
 * cones come from `/api/storms/active`. A track is drawn only while its storm is
 * live, so an ended storm vanishes at once even if that poll is older. Storms
 * don't move between GDACS updates: no MotionExtension. There are rarely more
 * than a handful, so plain arrays are fine.
 */
import type { Layer } from '@deck.gl/core'
import { IconLayer, PathLayer, PolygonLayer } from '@deck.gl/layers'
import type { KindStore } from '../live/KindStore'
import { stormColor } from './colors'
import { NO_DEPTH, glowIconAtlas } from './motionLayer'

export const STORM_LAYER_ID = 'storms'

/** One track fix: [lon, lat, epochSec | null, windKmh | null]. */
export type StormFix = [number, number, number | null, number | null]

/** A storm's full record from `/api/storms/active` or `/api/entity/storm/{id}`. */
export interface StormData {
  id: string
  lon: number
  lat: number
  /** Epoch of the latest fix. */
  t: number
  name?: string | null
  alert?: string | null
  wind_kmh?: number | null
  category?: string | null
  countries?: string[]
  url?: string | null
  episode?: number | null
  /** GDACS's last update, ISO. */
  updated?: string
  past?: StormFix[]
  forecast?: StormFix[]
  /** Outer ring of the uncertainty cone, [lon, lat], closed. */
  cone?: [number, number][] | null
  ended?: boolean
}

type LonLat = [number, number]

const ICON_PX = 26
const SELECTED_PX = 36
/** Forecast dash and gap, in degrees along the track. */
const DASH_DEG = 0.6
const GAP_DEG = 0.45

/**
 * Hurricane symbol, filled: a ring (the hole wound the other way) with two
 * comma arms, rotationally symmetric about the cell centre.
 */
function spiral(g: CanvasRenderingContext2D, ox: number): void {
  const c = 32
  g.moveTo(ox + c + 13, c)
  g.arc(ox + c, c, 13, 0, Math.PI * 2)
  g.moveTo(ox + c + 6, c)
  g.arc(ox + c, c, 6, 0, Math.PI * 2, true)
  // Top arm sweeping right, then the same rotated 180°. Wound like the ring
  // (non-zero fill), so where an arm meets the ring nothing cancels out.
  g.moveTo(ox + 27, 23)
  g.quadraticCurveTo(ox + 32, 14, ox + 50, 9)
  g.quadraticCurveTo(ox + 20, 12, ox + 19, 32)
  g.closePath()
  g.moveTo(ox + 37, 41)
  g.quadraticCurveTo(ox + 32, 50, ox + 14, 55)
  g.quadraticCurveTo(ox + 44, 52, ox + 45, 32)
}

let atlas: ReturnType<typeof glowIconAtlas<'storm'>> | null = null
function iconAtlas() {
  atlas ??= glowIconAtlas({ storm: spiral })
  return atlas
}

/** Shift longitudes by 360° where needed so a track across 180° stays continuous. */
export function unwrapLon(pts: readonly (readonly [number, number, ...unknown[]])[]): LonLat[] {
  const out: LonLat[] = []
  for (const p of pts) {
    let lon = p[0]
    const prev = out.at(-1)
    if (prev) {
      while (lon - prev[0] > 180) lon -= 360
      while (lon - prev[0] < -180) lon += 360
    }
    out.push([lon, p[1]])
  }
  return out
}

const r6 = (v: number) => Math.round(v * 1e6) / 1e6

/** Cut a path into dashes of `dash` degrees separated by `gap` degrees (planar lon/lat). */
export function dashes(path: readonly LonLat[], dash: number, gap: number): LonLat[][] {
  const out: LonLat[][] = []
  if (path.length < 2) return out
  let on = true
  let left = dash
  let cur: LonLat[] = [path[0]]
  for (let i = 1; i < path.length; i++) {
    let [x0, y0] = path[i - 1]
    const [x1, y1] = path[i]
    let rest = Math.hypot(x1 - x0, y1 - y0)
    while (rest > 1e-9) {
      const step = Math.min(left, rest)
      const f = step / rest
      const x = r6(x0 + (x1 - x0) * f)
      const y = r6(y0 + (y1 - y0) * f)
      if (on) cur.push([x, y])
      x0 = x
      y0 = y
      rest -= step
      left -= step
      if (left <= 1e-9) {
        if (on) out.push(cur)
        cur = [[x, y]]
        on = !on
        left = on ? dash : gap
      }
    }
  }
  if (on && cur.length >= 2) out.push(cur)
  return out
}

export interface StormLayerOptions {
  store: KindStore
  /** Full records from `/api/storms/active` (may lag the store by a poll). */
  storms: readonly StormData[]
  version: number
  visible: boolean
  selectedSlot: number | null
}

const rgba = (alert: string | null | undefined, a: number): [number, number, number, number] => {
  const c = stormColor(alert)
  return [c[0], c[1], c[2], a]
}

export function stormLayers(o: StormLayerOptions): Layer[] {
  const { store } = o
  const col = store.num
  const slots: number[] = []
  for (let i = 0; i < store.length; i++) {
    if (store.alive[i] === 1 && Number.isFinite(col.lon[i]) && Number.isFinite(col.lat[i])) slots.push(i)
  }
  const live = o.storms.filter((s) => store.has(s.id))
  const cones = live.filter((s) => (s.cone?.length ?? 0) >= 4)
  const pasts = live.filter((s) => (s.past?.length ?? 0) >= 2)
  const forecasts = live.flatMap((s) => {
    const fc = s.forecast ?? []
    if (!fc.length) return []
    const last = s.past?.at(-1)
    const start: LonLat = last ? [last[0], last[1]] : [s.lon, s.lat]
    return dashes(unwrapLon([start, ...fc]), DASH_DEG, GAP_DEG).map((path) => ({ path, alert: s.alert }))
  })
  const { canvas, mapping } = iconAtlas()

  return [
    new PolygonLayer<StormData>({
      id: 'storm-cones',
      data: cones,
      visible: o.visible,
      getPolygon: (d) => unwrapLon(d.cone ?? []),
      filled: true,
      stroked: true,
      getFillColor: (d) => rgba(d.alert, 38),
      getLineColor: (d) => rgba(d.alert, 110),
      lineWidthUnits: 'pixels',
      getLineWidth: 1,
      parameters: NO_DEPTH,
    }),
    new PathLayer<StormData>({
      id: 'storm-past',
      data: pasts,
      visible: o.visible,
      getPath: (d) => unwrapLon(d.past ?? []),
      getColor: (d) => rgba(d.alert, 220),
      widthUnits: 'pixels',
      getWidth: 2,
      capRounded: true,
      jointRounded: true,
      parameters: NO_DEPTH,
    }),
    new PathLayer<{ path: LonLat[]; alert?: string | null }>({
      id: 'storm-forecast',
      data: forecasts,
      visible: o.visible,
      getPath: (d) => d.path,
      getColor: (d) => rgba(d.alert, 150),
      widthUnits: 'pixels',
      getWidth: 1.5,
      parameters: NO_DEPTH,
    }),
    new IconLayer<number>({
      id: STORM_LAYER_ID,
      data: slots,
      visible: o.visible,
      pickable: true,
      iconAtlas: canvas as unknown as string,
      iconMapping: mapping,
      getIcon: () => 'storm',
      getPosition: (i) => [col.lon[i], col.lat[i], 0],
      getSize: (i) => (i === o.selectedSlot ? SELECTED_PX : ICON_PX),
      sizeUnits: 'pixels',
      getColor: (i) => rgba(store.str.alert[i], 245),
      getAngle: 0,
      updateTriggers: { getPosition: o.version, getColor: o.version, getSize: [o.version, o.selectedSlot] },
      parameters: NO_DEPTH,
    }),
  ]
}
