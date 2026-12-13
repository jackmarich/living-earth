/**
 * Earthquakes: rings sized by magnitude, colored by depth, fading with age.
 * Quakes under an hour old also get an expanding "pulse" ring, animated in
 * the shader by PulseExtension (one uniform per frame, no CPU work).
 */
import { LayerExtension, type Layer } from '@deck.gl/core'
import { ScatterplotLayer } from '@deck.gl/layers'
import type { KindStore } from '../live/KindStore'
import { NO_DEPTH } from './aircraftLayer'
import { PULSE_MAX_AGE_SEC, depthColor, magRadiusPx, quakeOpacity } from './colors'

export const QUAKE_LAYER_ID = 'earthquakes'
/** The globe shows the last 24 h. */
export const QUAKE_WINDOW_SEC = 24 * 3600
export const PULSE_PERIOD_MS = 2400

const glsl = String.raw

/** Expands rings and fades them over one period, all in sync. */
class PulseExtension extends LayerExtension {
  static extensionName = 'PulseExtension'

  getShaders() {
    return {
      modules: [
        {
          name: 'pulse',
          vs: 'layout(std140) uniform pulseUniforms { float phase; } pulse;\n',
          uniformTypes: { phase: 'f32' },
        },
      ],
      inject: {
        'vs:DECKGL_FILTER_SIZE': glsl`size *= 1.0 + 1.8 * pulse.phase;`,
        'vs:DECKGL_FILTER_COLOR': glsl`color.a *= (1.0 - pulse.phase) * (1.0 - pulse.phase);`,
      },
    }
  }

  draw(this: Layer) {
    const phase = (Date.now() % PULSE_PERIOD_MS) / PULSE_PERIOD_MS
    this.setShaderModuleProps({ pulse: { phase } })
  }
}

const pulseExtension = [new PulseExtension()]

export interface QuakeLayerOptions {
  store: KindStore
  version: number
  visible: boolean
  /** Server-clock seconds; ages are computed from it (refreshed about once a minute). */
  nowSec: number
  selectedSlot: number | null
}

export function quakeLayers(o: QuakeLayerOptions): Layer[] {
  const { store, nowSec } = o
  const n = store.num
  const age = (i: number) => nowSec - n.t[i]
  const shown = (i: number) =>
    store.alive[i] === 1 && Number.isFinite(n.lon[i]) && Number.isFinite(n.lat[i]) && !(age(i) > QUAKE_WINDOW_SEC)
  const pos = (i: number): [number, number, number] => (shown(i) ? [n.lon[i], n.lat[i], 0] : [0, 0, 0])
  const color = (i: number, alpha: number): [number, number, number, number] => {
    const c = depthColor(Number.isFinite(n.depth_km[i]) ? n.depth_km[i] : null)
    return [c[0], c[1], c[2], Math.round(255 * alpha * quakeOpacity(age(i)))]
  }
  const mag = (i: number) => (Number.isFinite(n.mag[i]) ? n.mag[i] : null)

  // Draw big quakes first so small ones on top stay clickable.
  const order: number[] = []
  for (let i = 0; i < store.length; i++) if (shown(i)) order.push(i)
  order.sort((a, b) => (mag(b) ?? 0) - (mag(a) ?? 0))
  const young = order.filter((i) => age(i) < PULSE_MAX_AGE_SEC)

  const layers: Layer[] = [
    new ScatterplotLayer<number>({
      id: QUAKE_LAYER_ID,
      data: order,
      visible: o.visible,
      pickable: true,
      stroked: true,
      filled: true,
      radiusUnits: 'pixels',
      lineWidthUnits: 'pixels',
      getPosition: pos,
      getRadius: (i) => magRadiusPx(mag(i)),
      getFillColor: (i) => color(i, 0.14),
      getLineColor: (i) => color(i, 0.95),
      getLineWidth: (i) => (i === o.selectedSlot ? 2.5 : 1.25),
      updateTriggers: { getLineWidth: o.selectedSlot },
      parameters: NO_DEPTH,
    }),
  ]
  if (young.length) {
    layers.push(
      new ScatterplotLayer<number>({
        id: 'earthquake-pulse',
        data: young,
        visible: o.visible,
        stroked: true,
        filled: false,
        radiusUnits: 'pixels',
        lineWidthUnits: 'pixels',
        getPosition: pos,
        getRadius: (i) => magRadiusPx(mag(i)),
        getLineColor: (i) => color(i, 0.9),
        getLineWidth: 1.5,
        parameters: NO_DEPTH,
        extensions: pulseExtension,
      }),
    )
  }
  return layers
}
