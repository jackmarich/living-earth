import { describe, expect, it } from 'vitest'
import config from './vite.config'

describe('vite dev proxy', () => {
  it('proxies /ws (websocket) and /api to the API on :8000', () => {
    const proxy = (config as { server?: { proxy?: Record<string, { target: string; ws?: boolean }> } }).server?.proxy
    expect(proxy?.['/ws']).toMatchObject({ ws: true })
    expect(proxy?.['/ws'].target).toMatch(/localhost:8000$/)
    expect(proxy?.['/api']).toMatchObject({ target: 'http://localhost:8000' })
  })
})
