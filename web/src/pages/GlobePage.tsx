import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { PickingInfo } from '@deck.gl/core'
import type { Map as MapLibreMap } from 'maplibre-gl'
import { Globe } from '../map/Globe'
import { useLive } from '../live/useLive'
import type { Kind } from '../live/protocol'
import { MotionExtension } from '../motion/MotionExtension'
import { AircraftMotion } from '../layers/aircraftMotion'
import { AIRCRAFT_LAYER_ID, aircraftMainLayer, aircraftOverlays } from '../layers/aircraftLayer'
import { QUAKE_LAYER_ID, quakeLayers } from '../layers/quakeLayer'
import { Header } from '../ui/Header'
import { LayersPanel } from '../ui/LayersPanel'
import { RightNowPanel } from '../ui/RightNowPanel'
import { DetailsPanel, type AircraftDetails, type QuakeDetails, type Selection } from '../ui/DetailsPanel'
import { Attribution } from '../ui/Attribution'
import { usePoll } from '../ui/usePoll'

const ALL_KINDS: Kind[] = ['aircraft', 'earthquake']
/** Quake ages (fade) are refreshed this often; the pulse itself animates on the GPU. */
const AGE_TICK_MS = 30_000

export function GlobePage() {
  const [kinds, setKinds] = useState<Kind[]>(ALL_KINDS)
  const live = useLive(kinds)
  const { client, layers: stores } = live
  const ac = stores.aircraft
  const eq = stores.earthquake
  // The stores are mutable; their version numbers are what changes per message.
  const acVersion = ac.version
  const eqVersion = eq.version

  // Glide state follows every change, before React renders the new layers.
  const [motion] = useState(() => new AircraftMotion())
  useEffect(
    () => client.subscribe((changes) => {
      const now = client.serverNow()
      for (const ch of changes) motion.apply(stores.aircraft, ch, now)
    }),
    [client, motion, stores],
  )
  const extensions = useMemo(() => {
    const nowMs = () => client.serverNow() * 1000
    return { arrow: new MotionExtension({ nowMs, orient: true }), ring: new MotionExtension({ nowMs }) }
  }, [client])

  const [ageNow, setAgeNow] = useState(() => client.serverNow())
  useEffect(() => {
    const id = setInterval(() => setAgeNow(client.serverNow()), AGE_TICK_MS)
    return () => clearInterval(id)
  }, [client])

  // -- selection ------------------------------------------------------------
  const [picked, setSelection] = useState<Selection | null>(null)
  // A selection whose layer is switched off is dropped.
  const selection = picked && kinds.includes(picked.kind) ? picked : null
  const entityUrl = selection ? `/api/entity/${selection.kind}/${encodeURIComponent(selection.id)}` : null
  const entity = usePoll<AircraftDetails | QuakeDetails>(entityUrl, selection?.kind === 'aircraft' ? 30_000 : 60_000)
  const store = selection ? stores[selection.kind] : null
  const selectedSlot = selection && store ? (store.slotOf(selection.id) ?? null) : null
  const liveRow = selectedSlot != null && store ? store.read(selectedSlot) : null

  useEffect(() => {
    if (!selection) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setSelection(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selection])

  const mapRef = useRef<MapLibreMap | null>(null)
  const onLoad = useCallback((map: MapLibreMap) => {
    mapRef.current = map
    // Dev only: drive the camera from the console / screenshots.
    if (import.meta.env.DEV) (window as unknown as { __map?: MapLibreMap }).__map = map
  }, [])

  const onClick = useCallback(
    (info: PickingInfo) => {
      if (info.layer?.id === AIRCRAFT_LAYER_ID && info.index >= 0) {
        const id = ac.ids[info.index]
        if (id) return setSelection({ kind: 'aircraft', id })
      }
      if (info.layer?.id === QUAKE_LAYER_ID && typeof info.object === 'number') {
        const id = eq.ids[info.object]
        if (id) return setSelection({ kind: 'earthquake', id })
      }
      setSelection(null)
    },
    [ac, eq],
  )

  const selectQuake = useCallback(
    (id: string) => {
      setSelection({ kind: 'earthquake', id })
      const slot = eq.slotOf(id)
      const map = mapRef.current
      if (slot === undefined || !map) return
      map.flyTo({ center: [eq.num.lon[slot], eq.num.lat[slot]], zoom: Math.max(map.getZoom(), 3), duration: 1800 })
    },
    [eq],
  )

  // -- layers ---------------------------------------------------------------
  const showAc = kinds.includes('aircraft')
  const showEq = kinds.includes('earthquake')
  const acSelected = selection?.kind === 'aircraft' ? selectedSlot : null
  const eqSelected = selection?.kind === 'earthquake' ? selectedSlot : null
  const trackData = selection?.kind === 'aircraft' ? (entity.data as AircraftDetails | null)?.track : null
  const track = useMemo(() => {
    if (!trackData || acSelected == null) return null
    const pts = trackData.map((p) => [p[0], p[1]] as [number, number])
    const lon = ac.num.lon[acSelected]
    const lat = ac.num.lat[acSelected]
    if (Number.isFinite(lon) && Number.isFinite(lat)) pts.push([lon, lat])
    return pts
    // acVersion: re-append the newest real position when it changes.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [trackData, acSelected, ac, acVersion])

  // The 10k-instance layer depends on data and visibility only; a selection
  // change or track poll rebuilds just the small overlay layers.
  const acMain = useMemo(
    () => aircraftMainLayer({ store: ac, motion, extension: extensions.arrow, version: acVersion, visible: showAc }),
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
  const eqLayers = useMemo(
    () => quakeLayers({ store: eq, version: eqVersion, visible: showEq, nowSec: ageNow, selectedSlot: eqSelected }),
    [eq, eqVersion, showEq, ageNow, eqSelected],
  )
  // Quakes under planes: rings are big and translucent, arrows are small.
  const layers = useMemo(() => [...eqLayers, ...acLayers], [eqLayers, acLayers])

  const toggle = useCallback((k: Kind) => {
    setKinds((ks) => (ks.includes(k) ? ks.filter((x) => x !== k) : [...ks, k]))
  }, [])

  const nowSec = client.serverNow()
  return (
    <div className="app">
      <Globe layers={layers} onLoad={onLoad} onClick={onClick} />
      <div className="vignette" aria-hidden="true" />
      <Header state={live.state} page="globe" everLive={live.lastUpdate > 0} />
      <div className="col col-left">
        <LayersPanel kinds={kinds} counts={{ aircraft: ac.count, earthquake: eq.count }} onToggle={toggle} />
      </div>
      <div className="col col-right">
        <RightNowPanel nowSec={nowSec} onSelectQuake={selectQuake} />
        {selection && (
          <DetailsPanel
            key={`${selection.kind}:${selection.id}`}
            selection={selection}
            live={liveRow}
            details={entity.data}
            error={entity.error}
            nowSec={nowSec}
            onClose={() => setSelection(null)}
          />
        )}
      </div>
      <Attribution />
    </div>
  )
}
