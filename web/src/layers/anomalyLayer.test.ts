import { describe, expect, it } from 'vitest'
import type { Layer } from '@deck.gl/core'
import type { ScatterplotLayerProps } from '@deck.gl/layers'
import { ANOMALY_COLOR, type Anomaly, type AnomalyType } from '../anomalies/model'
import { ANOMALY_CORE_LAYER_ID, ANOMALY_LAYER_ID, anomalyLayers } from './anomalyLayer'

function an(id: string, type: AnomalyType, ended = false): Anomaly {
  return {
    id,
    type,
    entity_kind: 'aircraft',
    entity_id: id,
    label: id,
    started_at: 1,
    updated_at: 2,
    ended_at: ended ? 3 : null,
    lon: 10,
    lat: 20,
    details: {},
    ended,
  }
}

const ALL: AnomalyType[] = ['emergency', 'circling', 'dark_ship', 'port_congestion']

const list = [
  an('a', 'emergency'),
  an('b', 'circling'),
  an('c', 'dark_ship'),
  an('d', 'port_congestion'),
  an('e', 'circling', true),
]

describe('anomalyLayers', () => {
  it('draws only active anomalies, in the pulsing layer and the static core', () => {
    const layers = anomalyLayers({ anomalies: list, visible: true, replaying: false, liveTypes: ALL })
    expect(layers.length).toBe(2)
    const main = layers.find((l) => l.id === ANOMALY_LAYER_ID)!
    expect((main.props.data as Anomaly[]).map((a) => a.id)).toEqual(['a', 'b', 'c', 'd'])
    expect(main.props.pickable).toBe(true)
    for (const l of layers) expect((l.props.data as Anomaly[]).length).toBe(4)
  })

  it('is empty when hidden or replaying', () => {
    expect(anomalyLayers({ anomalies: list, visible: false, replaying: false, liveTypes: ALL })).toEqual([])
    expect(anomalyLayers({ anomalies: list, visible: true, replaying: true, liveTypes: ALL })).toEqual([])
  })

  it('is empty without data', () => {
    expect(anomalyLayers({ anomalies: [], visible: true, replaying: false, liveTypes: ALL })).toEqual([])
  })

  it('colors each ring by type', () => {
    const main: Layer = anomalyLayers({ anomalies: list, visible: true, replaying: false, liveTypes: ALL })[0]
    const color = (main.props as ScatterplotLayerProps<Anomaly>).getLineColor as unknown as (a: Anomaly) => number[]
    for (const a of list.slice(0, 4)) expect(color(a).slice(0, 3)).toEqual(ANOMALY_COLOR[a.type])
  })

  it('when detection is not live, draws dim static markers and no pulsing ring', () => {
    const layers = anomalyLayers({ anomalies: list, visible: true, replaying: false, liveTypes: [] })
    expect(layers.map((l) => l.id)).toEqual([ANOMALY_CORE_LAYER_ID])
    const core = layers[0]
    expect(core.props.extensions ?? []).toEqual([])
    expect((core.props.data as Anomaly[]).length).toBe(4)
    expect(core.props.pickable).toBe(true)
    const props = core.props as ScatterplotLayerProps<Anomaly>
    const line = props.getLineColor as unknown as (a: Anomaly) => number[]
    const fill = props.getFillColor as unknown as (a: Anomaly) => number[]
    const liveLayers = anomalyLayers({ anomalies: list, visible: true, replaying: false, liveTypes: ALL })
    const liveCore = liveLayers.find((l) => l.id === ANOMALY_CORE_LAYER_ID)!.props as ScatterplotLayerProps<Anomaly>
    const liveLine = liveCore.getLineColor as unknown as (a: Anomaly) => number[]
    expect(line(list[0])[3]).toBeLessThan(liveLine(list[0])[3])
    expect(fill(list[0])[3]).toBeLessThan(70)
  })

  it('only paused types are dim: live types keep pulsing', () => {
    const liveTypes: AnomalyType[] = ['emergency', 'circling']
    const layers = anomalyLayers({ anomalies: list, visible: true, replaying: false, liveTypes })
    const pulse = layers.find((l) => l.id === ANOMALY_LAYER_ID)!
    expect((pulse.props.data as Anomaly[]).map((a) => a.id)).toEqual(['a', 'b'])
    const core = layers.find((l) => l.id === ANOMALY_CORE_LAYER_ID)!
    expect((core.props.data as Anomaly[]).map((a) => a.id)).toEqual(['a', 'b', 'c', 'd'])
    const line = (core.props as ScatterplotLayerProps<Anomaly>).getLineColor as unknown as (a: Anomaly) => number[]
    expect(line(list[2])[3]).toBeLessThan(line(list[0])[3])
  })
})
