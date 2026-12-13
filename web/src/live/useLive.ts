import { useEffect, useState, useSyncExternalStore } from 'react'
import { LiveClient, type LiveView } from './LiveClient'
import type { Kind } from './protocol'

const subscribers = new WeakMap<LiveClient, (cb: () => void) => () => void>()

/**
 * A stable `subscribe` per client for useSyncExternalStore. An inline arrow
 * would be a new function every render, making React unsubscribe and
 * resubscribe on each one.
 */
export function subscribeFor(client: LiveClient): (cb: () => void) => () => void {
  let fn = subscribers.get(client)
  if (!fn) {
    fn = (cb) => client.subscribe(() => cb())
    subscribers.set(client, fn)
  }
  return fn
}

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

  const view = useSyncExternalStore(subscribeFor(client), () => client.view)
  return { ...view, client, layers: client.layers }
}
