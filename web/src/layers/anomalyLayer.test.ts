import { describe, expect, it } from 'vitest'
import type { Layer } from '@deck.gl/core'
import type { ScatterplotLayerProps } from '@deck.gl/layers'
import { ANOMALY_COLOR, type Anomaly, type AnomalyType } from '../anomalies/model'
import { ANOMALY_LAYER_ID, anomalyLayers } from './anomalyLayer'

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

const list = [an('a', 'emergency'), an('b', 'circling'), an('c', 'dark_ship'), an('d', 'port_congestion'), an('e', 'circling', true)]

describe('anomalyLayers', () => {
  it('draws only active anomalies, in the pulsing layer and the static core', () => {
    const layers = anomalyLayers({ anomalies: list, visible: true, replaying: false })
    expect(layers.length).toBe(2)
    const main = layers.find((l) => l.id === ANOMALY_LAYER_ID)!
    expect((main.props.data as Anomaly[]).map((a) => a.id)).toEqual(['a', 'b', 'c', 'd'])
    expect(main.props.pickable).toBe(true)
    for (const l of layers) expect((l.props.data as Anomaly[]).length).toBe(4)
  })

  it('is empty when hidden or replaying', () => {
    expect(anomalyLayers({ anomalies: list, visible: false, replaying: false })).toEqual([])
    expect(anomalyLayers({ anomalies: list, visible: true, replaying: true })).toEqual([])
  })

  it('is empty without data', () => {
    expect(anomalyLayers({ anomalies: [], visible: true, replaying: false })).toEqual([])
  })

  it('colors each ring by type', () => {
    const main: Layer = anomalyLayers({ anomalies: list, visible: true, replaying: false })[0]
    const color = (main.props as ScatterplotLayerProps<Anomaly>).getLineColor as unknown as (a: Anomaly) => number[]
    for (const a of list.slice(0, 4)) expect(color(a).slice(0, 3)).toEqual(ANOMALY_COLOR[a.type])
  })
})
