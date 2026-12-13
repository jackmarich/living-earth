import { describe, expect, it } from 'vitest'
import { ORIENT_OFFSET_DEG } from './orient'

/**
 * Where a nose-up icon's nose ends up on screen after deck.gl's IconLayer
 * rotates it by `angleDeg`, copied from icon-layer-vertex.glsl:
 *   pixelOffset = rotate_by_angle(pixelOffset, angle); pixelOffset.y *= -1.0
 * with rotate_by_angle = mat2(c, -s, s, c) * v (GLSL matrices are
 * column-major). Pixel offsets start y-down (texture rows); the flip makes
 * them y-up like clip space. Returns the nose direction in degrees, CCW from
 * screen-right, y up.
 */
function deckNoseDirection(angleDeg: number): number {
  const a = (angleDeg * Math.PI) / 180
  const c = Math.cos(a)
  const s = Math.sin(a)
  const [x, y] = [0, -1] // nose: top of the texture
  const rx = c * x + s * y
  const ry = -s * x + c * y
  return (Math.atan2(-ry, rx) * 180) / Math.PI
}

const norm = (d: number) => ((d % 360) + 540) % 360 - 180

describe('orient offset', () => {
  it.each([0, 45, 90, 135, 180, -90, -30, 12.5])(
    'points the icon nose along on-screen travel direction %s°',
    (phi) => {
      const nose = deckNoseDirection(phi + ORIENT_OFFSET_DEG)
      expect(norm(nose - phi)).toBeCloseTo(0, 6)
    },
  )
})
