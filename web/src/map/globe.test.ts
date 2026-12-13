import { describe, expect, it } from 'vitest'
import { INTERACTION_EVENTS } from './interaction'

describe('Globe', () => {
  it('stops auto-rotate on mousedown/touchstart/wheel only (no redundant dragstart)', () => {
    expect([...INTERACTION_EVENTS]).toEqual(['mousedown', 'touchstart', 'wheel'])
  })
})
