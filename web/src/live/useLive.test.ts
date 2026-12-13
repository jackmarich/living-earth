import { describe, expect, it, vi } from 'vitest'
import { subscribeFor } from './useLive'
import type { LiveClient } from './LiveClient'

describe('useLive subscribe', () => {
  it('is the same function for the same client (no resubscribe each render)', () => {
    const fake = { subscribe: vi.fn(() => () => {}) } as unknown as LiveClient
    expect(subscribeFor(fake)).toBe(subscribeFor(fake))
    const other = { subscribe: vi.fn(() => () => {}) } as unknown as LiveClient
    expect(subscribeFor(other)).not.toBe(subscribeFor(fake))
  })

  it('forwards notifications and unsubscribes', () => {
    const listeners = new Set<() => void>()
    const fake = {
      subscribe: (cb: () => void) => {
        listeners.add(cb)
        return () => listeners.delete(cb)
      },
    } as unknown as LiveClient
    const cb = vi.fn()
    const unsub = subscribeFor(fake)(cb)
    listeners.forEach((l) => l())
    expect(cb).toHaveBeenCalledTimes(1)
    unsub()
    expect(listeners.size).toBe(0)
  })
})
