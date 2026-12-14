/**
 * Unusual activity: a pulsing ring per active anomaly (PulseExtension) over a
 * static inner ring, so a marker stays visible between pulses. Ended episodes
 * are not drawn; during a replay the layer is hidden (anomalies are live-only).
 * When detection is not live (detectors stale or unknown, or the poll failed)
 * the markers are drawn dim and static: no pulsing ring, so nothing looks live.
 */
import type { Layer } from '@deck.gl/core'
import { ScatterplotLayer } from '@deck.gl/layers'
import { ANOMALY_COLOR, type Anomaly } from '../anomalies/model'
import { NO_DEPTH } from './motionLayer'
import { PulseExtension } from './pulse'

export const ANOMALY_LAYER_ID = 'anomalies'
/** The static inner ring; pickable too, so the middle of a marker is clickable. */
export const ANOMALY_CORE_LAYER_ID = 'anomalies-core'

const pulseExtension = [new PulseExtension()]

export interface AnomalyLayerOptions {
  anomalies: Anomaly[]
  visible: boolean
  replaying: boolean
  /** detectionLive(): false draws dim, static markers. */
  live: boolean
}

type RGBA = [number, number, number, number]
const lineColor = (a: Anomaly): RGBA => [...ANOMALY_COLOR[a.type], 235]
const fillColor = (a: Anomaly): RGBA => [...ANOMALY_COLOR[a.type], 70]
const dimLineColor = (a: Anomaly): RGBA => [...ANOMALY_COLOR[a.type], 110]
const dimFillColor = (a: Anomaly): RGBA => [...ANOMALY_COLOR[a.type], 30]
const position = (a: Anomaly): [number, number, number] => [a.lon, a.lat, 0]

export function anomalyLayers(o: AnomalyLayerOptions): Layer[] {
  if (!o.visible || o.replaying) return []
  const data = o.anomalies.filter((a) => !a.ended && Number.isFinite(a.lon) && Number.isFinite(a.lat))
  if (data.length === 0) return []
  const core = new ScatterplotLayer<Anomaly>({
    id: ANOMALY_CORE_LAYER_ID,
    data,
    pickable: true,
    stroked: true,
    filled: true,
    radiusUnits: 'pixels',
    lineWidthUnits: 'pixels',
    getPosition: position,
    getRadius: 7,
    getFillColor: o.live ? fillColor : dimFillColor,
    getLineColor: o.live ? lineColor : dimLineColor,
    getLineWidth: 2,
    parameters: NO_DEPTH,
    updateTriggers: { getFillColor: o.live, getLineColor: o.live },
  })
  if (!o.live) return [core]
  return [
    core,
    new ScatterplotLayer<Anomaly>({
      id: ANOMALY_LAYER_ID,
      data,
      pickable: true,
      stroked: true,
      filled: false,
      radiusUnits: 'pixels',
      lineWidthUnits: 'pixels',
      getPosition: position,
      getRadius: 14,
      getLineColor: lineColor,
      getLineWidth: 2,
      parameters: NO_DEPTH,
      extensions: pulseExtension,
    }),
  ]
}
