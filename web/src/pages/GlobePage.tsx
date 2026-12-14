import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { PickingInfo } from '@deck.gl/core'
import type { Map as MapLibreMap } from 'maplibre-gl'
import { Globe } from '../map/Globe'
import { useLive } from '../live/useLive'
import type { Kind } from '../live/protocol'
import { MotionExtension } from '../motion/MotionExtension'
import { AircraftMotion } from '../layers/aircraftMotion'
import { AIRCRAFT_LAYER_ID, aircraftMainLayer, aircraftOverlays } from '../layers/aircraftLayer'
import { selectedTrail } from '../layers/trail'
import { QUAKE_LAYER_ID, quakeLayers } from '../layers/quakeLayer'
import { FIRE_LAYER_ID, fireLayers } from '../layers/fireLayer'
import { VESSEL_LAYER_ID, VesselMotion, vesselMainLayer, vesselOverlays } from '../layers/vesselLayer'
import { STORM_LAYER_ID, stormLayers, type StormData } from '../layers/stormLayer'
import { ANOMALY_CORE_LAYER_ID, ANOMALY_LAYER_ID, anomalyLayers } from '../layers/anomalyLayer'
import {
  ANOMALIES_POLL_MS,
  liveTypes,
  unusualCountText,
  type AnomaliesResponse,
  type Anomaly,
  type AnomalyType,
} from '../anomalies/model'
import { Header } from '../ui/Header'
import { LayersPanel } from '../ui/LayersPanel'
import { RightNowPanel } from '../ui/RightNowPanel'
import { DetailsPanel, type AircraftDetails, type EntityDetails, type Selection, type VesselDetails } from '../ui/DetailsPanel'
import { Attribution } from '../ui/Attribution'
import { usePoll } from '../ui/usePoll'
import { Timeline } from '../ui/Timeline'
import { ReplayController } from '../replay/ReplayController'

const ALL_KINDS: Kind[] = ['aircraft', 'earthquake', 'vessel', 'fire', 'storm']
/**
 * Details poll per kind: planes move fast, ships and quakes barely change, fires
 * come in satellite passes, GDACS revises a storm every ~6 h.
 */
const DETAILS_POLL_MS: Record<Kind, number> = {
  aircraft: 30_000, earthquake: 60_000, vessel: 60_000, fire: 120_000, storm: 300_000,
}
/** Storm tracks and cones are refetched when a storm's row changes, and at least this often. */
const STORMS_POLL_MS = 600_000
/** Quake and fire ages (fade) are refreshed this often; the pulse itself animates on the GPU. */
const AGE_TICK_MS = 30_000
/** In replay, ages move up to 60x faster. */
const REPLAY_AGE_TICK_MS = 1000

export function GlobePage() {
  const [kinds, setKinds] = useState<Kind[]>(ALL_KINDS)
  // Unusual activity comes from /api/anomalies, not the WebSocket, so it is not a `Kind`.
  const [showUnusual, setShowUnusual] = useState(true)
  const anomalies = usePoll<AnomaliesResponse>('/api/anomalies', ANOMALIES_POLL_MS)
  const live = useLive(kinds)
  const { client, layers: stores } = live
  const ac = stores.aircraft
  const eq = stores.earthquake
  const vs = stores.vessel
  const fi = stores.fire
  const st = stores.storm
  // The stores are mutable; their version numbers are what changes per message.
  const acVersion = ac.version
  const eqVersion = eq.version
  const vsVersion = vs.version
  const fiVersion = fi.version
  const stVersion = st.version

  // -- replay -----------------------------------------------------------------
  // The replay controller writes into the same stores and notifies through the
  // client, so layers and glide state follow it exactly as they follow live.
  const [replay] = useState(
    () =>
      new ReplayController({
        stores: client.layers,
        serverNow: () => client.serverNow(),
        emit: (changes) => client.notify(changes),
        onEnd: () => client.resume(), // reached now: the stores are empty, resync live
        kinds,
      }),
  )
  const replaySubscribe = useCallback((cb: () => void) => replay.subscribe(cb), [replay])
  const replayView = useSyncExternalStore(replaySubscribe, () => replay.view)
  const replaying = replayView.active
  useEffect(() => replay.setKinds(kinds), [replay, kinds])
  useEffect(() => () => replay.stop(), [replay])
  const enterReplay = useCallback(
    (at: number) => {
      client.pause() // closes the socket and clears the live rows
      replay.start(at)
    },
    [client, replay],
  )
  const goLive = useCallback(() => {
    replay.stop() // clears the replayed rows
    client.resume() // fresh snapshot
  }, [client, replay])
  /** The clock everything is drawn at: live server time, or the replay clock. */
  const clock = useCallback(() => (replay.active ? replay.nowSec() : client.serverNow()), [client, replay])
  const serverNow = useCallback(() => client.serverNow(), [client])

  // Glide state follows every change, before React renders the new layers.
  // Each GlideMotion ignores changes of other kinds.
  const [motion] = useState(() => new AircraftMotion())
  const [vsMotion] = useState(() => new VesselMotion())
  useEffect(
    () => client.subscribe((changes) => {
      const now = clock()
      for (const ch of changes) {
        motion.apply(stores.aircraft, ch, now)
        vsMotion.apply(stores.vessel, ch, now)
      }
    }),
    [client, motion, vsMotion, stores, clock],
  )
  const extensions = useMemo(() => {
    const nowMs = () => clock() * 1000
    // One oriented extension per icon layer; one plain one shared by the rings.
    return {
      plane: new MotionExtension({ nowMs, orient: true }),
      ship: new MotionExtension({ nowMs, orient: true }),
      ring: new MotionExtension({ nowMs }),
    }
  }, [clock])

  const [ageNow, setAgeNow] = useState(() => client.serverNow())
  useEffect(() => {
    const id = setInterval(() => setAgeNow(clock()), replaying ? REPLAY_AGE_TICK_MS : AGE_TICK_MS)
    return () => clearInterval(id)
  }, [clock, replaying])

  // -- selection ------------------------------------------------------------
  // Each selection belongs to live or to replay: switching between them drops it.
  const [picked, setPicked] = useState<{ sel: Selection; replay: boolean } | null>(null)
  const setSelection = useCallback(
    (sel: Selection | null) => setPicked(sel && { sel, replay: replay.active }),
    [replay],
  )
  // A selection whose layer is switched off is dropped.
  const selection =
    picked && picked.replay === replaying && (picked.sel.kind === 'anomaly' ? showUnusual : kinds.includes(picked.sel.kind))
      ? picked.sel
      : null
  // An anomaly selection has no entity of its own; the others do.
  const entSel = selection && selection.kind !== 'anomaly' ? selection : null
  // Replay details come from the store row alone: the entity endpoint describes now, not then.
  const entityUrl = entSel && !replaying ? `/api/entity/${entSel.kind}/${encodeURIComponent(entSel.id)}` : null
  const entity = usePoll<EntityDetails>(entityUrl, entSel ? DETAILS_POLL_MS[entSel.kind] : 60_000)
  const store = entSel ? stores[entSel.kind] : null
  const selectedSlot = entSel && store ? (store.slotOf(entSel.id) ?? null) : null
  const liveRow = selectedSlot != null && store ? store.read(selectedSlot) : null

  useEffect(() => {
    if (!selection) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setSelection(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selection, setSelection])

  const mapRef = useRef<MapLibreMap | null>(null)
  const onLoad = useCallback((map: MapLibreMap) => {
    mapRef.current = map
    // Dev only: drive the camera from the console / screenshots.
    if (import.meta.env.DEV) (window as unknown as { __map?: MapLibreMap }).__map = map
  }, [])

  const selectAnomaly = useCallback(
    (a: Anomaly) => {
      const map = mapRef.current
      map?.flyTo({ center: [a.lon, a.lat], zoom: Math.max(map.getZoom(), 5), duration: 1800 })
      if ((a.entity_kind === 'aircraft' || a.entity_kind === 'vessel') && a.entity_id != null) {
        const kind = a.entity_kind
        if (stores[kind].slotOf(a.entity_id) != null) return setSelection({ kind, id: a.entity_id })
      }
      setSelection({ kind: 'anomaly', id: a.id })
    },
    [stores, setSelection],
  )

  const onClick = useCallback(
    (info: PickingInfo) => {
      if (
        (info.layer?.id === ANOMALY_LAYER_ID || info.layer?.id === ANOMALY_CORE_LAYER_ID) &&
        info.object &&
        !replaying
      ) {
        return selectAnomaly(info.object as Anomaly)
      }
      if (info.layer?.id === AIRCRAFT_LAYER_ID && info.index >= 0) {
        const id = ac.ids[info.index]
        if (id) return setSelection({ kind: 'aircraft', id })
      }
      if (info.layer?.id === VESSEL_LAYER_ID && info.index >= 0) {
        const id = vs.ids[info.index]
        if (id) return setSelection({ kind: 'vessel', id })
      }
      if (info.layer?.id === QUAKE_LAYER_ID && typeof info.object === 'number') {
        const id = eq.ids[info.object]
        if (id) return setSelection({ kind: 'earthquake', id })
      }
      if (info.layer?.id === FIRE_LAYER_ID && typeof info.object === 'number') {
        const id = fi.ids[info.object]
        if (id) return setSelection({ kind: 'fire', id })
      }
      if (info.layer?.id === STORM_LAYER_ID && typeof info.object === 'number') {
        const id = st.ids[info.object]
        if (id) return setSelection({ kind: 'storm', id })
      }
      setSelection(null)
    },
    [ac, eq, vs, fi, st, setSelection, selectAnomaly, replaying],
  )

  const selectQuake = useCallback(
    (id: string) => {
      setSelection({ kind: 'earthquake', id })
      const slot = eq.slotOf(id)
      const map = mapRef.current
      if (slot === undefined || !map) return
      map.flyTo({ center: [eq.num.lon[slot], eq.num.lat[slot]], zoom: Math.max(map.getZoom(), 3), duration: 1800 })
    },
    [eq, setSelection],
  )

  // -- layers ---------------------------------------------------------------
  const showAc = kinds.includes('aircraft')
  const showEq = kinds.includes('earthquake')
  const showVs = kinds.includes('vessel')
  const showFi = kinds.includes('fire')
  const showSt = kinds.includes('storm')
  const acSelected = selection?.kind === 'aircraft' ? selectedSlot : null
  const eqSelected = selection?.kind === 'earthquake' ? selectedSlot : null
  const vsSelected = selection?.kind === 'vessel' ? selectedSlot : null
  const fiSelected = selection?.kind === 'fire' ? selectedSlot : null
  const stSelected = selection?.kind === 'storm' ? selectedSlot : null
  // Which storms are live and at which fix: a change refetches the tracks at once.
  const stormKey = useMemo(
    () => st.liveIds().sort().map((id) => `${id}@${st.num.t[st.slotOf(id)!]}`).join(','),
    // oxlint-disable-next-line react-hooks/exhaustive-deps
    [st, stVersion],
  )
  const activeUrl = showSt && stormKey ? `/api/storms/active?v=${encodeURIComponent(stormKey)}` : null
  const active = usePoll<StormData[]>(activeUrl, STORMS_POLL_MS)
  const trackData = selection?.kind === 'aircraft' ? (entity.data as AircraftDetails | null)?.track : null
  const track = useMemo(() => {
    if (!trackData || acSelected == null) return null
    return selectedTrail(trackData, motion.state(ac, acSelected), clock())
    // acVersion / ageNow: re-extend the trail to where the plane is drawn now.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [trackData, acSelected, ac, motion, clock, acVersion, ageNow])

  // The 10k-instance layer depends on data and visibility only; a selection
  // change or track poll rebuilds just the small overlay layers.
  const acMain = useMemo(
    () => aircraftMainLayer({ store: ac, motion, extension: extensions.plane, version: acVersion, visible: showAc }),
    [ac, motion, extensions, acVersion, showAc],
  )
  const acOverlays = useMemo(
    () =>
      aircraftOverlays({
        store: ac, motion, extension: extensions.ring, version: acVersion, visible: showAc, selectedSlot: acSelected, track,
      }),
    [ac, motion, extensions, acVersion, showAc, acSelected, track],
  )
  const acLayers = useMemo(
    () => [acOverlays.track, acMain, acOverlays.ring].filter((l): l is NonNullable<typeof l> => l !== null),
    [acMain, acOverlays],
  )
  const vsTrackData = selection?.kind === 'vessel' ? (entity.data as VesselDetails | null)?.track : null
  const vsTrack = useMemo(() => {
    if (!vsTrackData || vsSelected == null) return null
    return selectedTrail(vsTrackData, vsMotion.state(vs, vsSelected), clock())
    // vsVersion / ageNow: re-extend the trail to where the ship is drawn now.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [vsTrackData, vsSelected, vs, vsMotion, clock, vsVersion, ageNow])
  const vsMain = useMemo(
    () => vesselMainLayer({ store: vs, motion: vsMotion, extension: extensions.ship, version: vsVersion, visible: showVs }),
    [vs, vsMotion, extensions, vsVersion, showVs],
  )
  const vsOverlays = useMemo(
    () =>
      vesselOverlays({
        store: vs, motion: vsMotion, extension: extensions.ring, version: vsVersion, visible: showVs,
        selectedSlot: vsSelected, track: vsTrack,
      }),
    [vs, vsMotion, extensions, vsVersion, showVs, vsSelected, vsTrack],
  )
  const vsLayers = useMemo(
    () => [vsOverlays.track, vsMain, vsOverlays.ring].filter((l): l is NonNullable<typeof l> => l !== null),
    [vsMain, vsOverlays],
  )
  const eqLayers = useMemo(
    () => quakeLayers({ store: eq, version: eqVersion, visible: showEq, nowSec: ageNow, selectedSlot: eqSelected }),
    [eq, eqVersion, showEq, ageNow, eqSelected],
  )
  const fiLayers = useMemo(
    () => fireLayers({ store: fi, version: fiVersion, visible: showFi, nowSec: ageNow, selectedSlot: fiSelected }),
    [fi, fiVersion, showFi, ageNow, fiSelected],
  )
  const stLayers = useMemo(
    () => stormLayers({ store: st, storms: active.data ?? [], version: stVersion, visible: showSt, selectedSlot: stSelected }),
    [st, active.data, stVersion, showSt, stSelected],
  )
  const anomalyList = useMemo(() => anomalies.data?.anomalies ?? [], [anomalies.data])
  // Per type: a stale or unknown detector's markers are dim and static, and its durations
  // stop at the last check; the others stay live. Keyed by string so the memo is stable.
  const liveKey = liveTypes(anomalies.data, anomalies.error).join(',')
  const anomaliesLive = useMemo(() => (liveKey ? (liveKey.split(',') as AnomalyType[]) : []), [liveKey])
  const unusualLayers = useMemo(
    () => anomalyLayers({ anomalies: anomalyList, visible: showUnusual, replaying, liveTypes: anomaliesLive }),
    [anomalyList, showUnusual, replaying, anomaliesLive],
  )
  // Fires (on the ground) under storm cones and tracks under quakes under ships
  // under planes: rings are big and translucent, planes fly over the sea.
  // Unusual-activity markers go on top of everything.
  const layers = useMemo(
    () => [...fiLayers, ...stLayers, ...eqLayers, ...vsLayers, ...acLayers, ...unusualLayers],
    [fiLayers, stLayers, eqLayers, vsLayers, acLayers, unusualLayers],
  )

  const toggle = useCallback((k: Kind) => {
    setKinds((ks) => (ks.includes(k) ? ks.filter((x) => x !== k) : [...ks, k]))
  }, [])

  const nowSec = clock()
  return (
    <div className="app">
      <Globe layers={layers} onLoad={onLoad} onClick={onClick} />
      <div className="vignette" aria-hidden="true" />
      <Header state={live.state} page="globe" everLive={live.lastUpdate > 0} replayClock={replaying ? clock : null} />
      <div className="col col-left">
        <LayersPanel
          kinds={kinds}
          counts={{ aircraft: ac.count, earthquake: eq.count, vessel: vs.count, fire: fi.count, storm: st.count }}
          onToggle={toggle}
          unusual={{
            on: showUnusual,
            text: unusualCountText(showUnusual, anomalies.data, anomalies.error),
            onToggle: () => setShowUnusual((v) => !v),
          }}
        />
      </div>
      <div className="col col-right">
        <RightNowPanel
          nowSec={client.serverNow()}
          onSelectQuake={selectQuake}
          anomalies={anomalies.data}
          anomaliesError={anomalies.error}
          onSelectAnomaly={selectAnomaly}
          replaying={replaying}
        />
        {selection && (
          <DetailsPanel
            key={`${selection.kind}:${selection.id}`}
            selection={selection}
            live={liveRow}
            details={entity.data}
            error={entity.error}
            nowSec={nowSec}
            anomalies={replaying ? [] : anomalyList}
            liveTypes={anomaliesLive}
            onClose={() => setSelection(null)}
          />
        )}
      </div>
      {/* One bottom stack: the credit line sits under the bar however many lines it wraps to. */}
      <div className="bottom">
        <Timeline replay={replay} serverNow={serverNow} onEnter={enterReplay} onLive={goLive} escapeBusy={selection !== null} />
        <Attribution />
      </div>
    </div>
  )
}
