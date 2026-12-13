import { useEffect, useState, useSyncExternalStore } from 'react'
import { LiveClient, type LiveView } from './LiveClient'
import type { Kind } from './protocol'

/**
 * Connects to the live feed for `kinds` while the calling component is mounted.
 *
 * Returns the (mutable) client and its stores plus the connection view. The
 * component re-renders at most once per server message; per-message data lives
 * in `client.layers[kind]` and is read by layers, not through React state.
 */
export function useLive(kinds: Kind[]): LiveView & { client: LiveClient; layers: LiveClient['layers'] } {
  const key = [...kinds].sort().join(',')
  const [client] = useState(() => new LiveClient({ kinds }))

  useEffect(() => {
    client.setKinds(key ? (key.split(',') as Kind[]) : [])
  }, [client, key])

  useEffect(() => {
    client.start()
    return () => client.stop()
  }, [client])

  const view = useSyncExternalStore(
    (cb) => client.subscribe(() => cb()),
    () => client.view,
  )
  return { ...view, client, layers: client.layers }
}
