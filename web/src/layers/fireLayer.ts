/**
 * Fires: one dot per 0.1° cell of NASA FIRMS detections (last 24 h). Radius
 * from the detection count, color from the cell's max FRP, fading as its newest
 * detection ages. A larger, faint additive copy underneath gives a cheap glow
 * where fires cluster. Cells don't move: no MotionExtension.
 */
import type { Layer } from '@deck.gl/core'
import { ScatterplotLayer } from '@deck.gl/layers'
import type { KindStore } from '../live/KindStore'
import { NO_DEPTH } from './motionLayer'
import { fireColor, fireOpacity, fireRadiusPx } from './colors'

export const FIRE_LAYER_ID = 'fires'
/** Cells live 24 h after their newest detection (the API removes them then). */
export const FIRE_WINDOW_SEC = 24 * 3600

const GLOW_SCALE = 2.5
const GLOW_ALPHA = 0.12
/** Additive color, so overlapping glows brighten instead of piling up opaque. */
const GLOW_PARAMS = {
  ...NO_DEPTH,
  blend: true,
  blendColorOperation: 'add',
  blendColorSrcFactor: 'src-alpha',
  blendColorDstFactor: 'one',
  blendAlphaOperation: 'add',
  blendAlphaSrcFactor: 'one',
  blendAlphaDstFactor: 'one-minus-src-alpha',
} as const

const SELECTED_RING: [number, number, number, number] = [255, 255, 255, 235]

export interface FireLayerOptions {
  store: KindStore
  version: number
  visible: boolean
  /** Server-clock seconds; ages are computed from it (refreshed every half minute). */
  nowSec: number
  selectedSlot: number | null
}

export function fireLayers(o: FireLayerOptions): Layer[] {
  const { store, nowSec } = o
  const col = store.num
  const age = (i: number) => nowSec - col.t[i]
  const frp = (i: number) => (Number.isFinite(col.frp[i]) ? col.frp[i] : null)
  const count = (i: number) => (Number.isFinite(col.n[i]) ? col.n[i] : null)
  const pos = (i: number): [number, number, number] => [col.lon[i], col.lat[i], 0]
  const color = (i: number, alpha: number): [number, number, number, number] => {
    const c = fireColor(frp(i))
    return [c[0], c[1], c[2], Math.round(255 * alpha * fireOpacity(age(i)))]
  }

  // Coolest first, so the hottest cells are drawn (and picked) on top.
  const order: number[] = []
  for (let i = 0; i < store.length; i++) {
    if (store.alive[i] === 1 && Number.isFinite(col.lon[i]) && Number.isFinite(col.lat[i]) && !(age(i) > FIRE_WINDOW_SEC)) {
      order.push(i)
    }
  }
  order.sort((a, b) => (frp(a) ?? 0) - (frp(b) ?? 0))

  return [
    new ScatterplotLayer<number>({
      id: 'fires-glow',
      data: order,
      visible: o.visible,
      radiusUnits: 'pixels',
      getPosition: pos,
      getRadius: (i) => fireRadiusPx(count(i)) * GLOW_SCALE,
      getFillColor: (i) => color(i, GLOW_ALPHA),
      parameters: GLOW_PARAMS,
    }),
    new ScatterplotLayer<number>({
      id: FIRE_LAYER_ID,
      data: order,
      visible: o.visible,
      pickable: true,
      stroked: true,
      filled: true,
      radiusUnits: 'pixels',
      lineWidthUnits: 'pixels',
      getPosition: pos,
      getRadius: (i) => fireRadiusPx(count(i)),
      getFillColor: (i) => color(i, 1),
      getLineColor: SELECTED_RING,
      getLineWidth: (i) => (i === o.selectedSlot ? 2 : 0),
      updateTriggers: { getLineWidth: o.selectedSlot },
      parameters: NO_DEPTH,
    }),
  ]
}
