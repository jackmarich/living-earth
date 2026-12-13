/**
 * GPU dead reckoning for IconLayer / ScatterplotLayer.
 *
 * The layer's own `getPosition` is the LAST REAL position. This extension adds
 * per-instance attributes (glide start position, speed, heading, observed
 * time, glide start time) and one uniform (current time). The vertex shader
 * runs `motionPosition()` from predict.ts and substitutes the result for the
 * layer's `instancePositions`, so drawing, globe occlusion and GPU picking all
 * use the predicted spot. Nothing is recomputed on the CPU per frame.
 *
 * Usage (Task 11):
 *   new ScatterplotLayer<Plane, MotionExtensionProps<Plane>>({
 *     data, getPosition: p => [p.lon, p.lat],
 *     getGlideFrom: p => p.glideFrom, getSpeed: p => p.speedMs,
 *     getHeading: p => p.headingDeg, getObservedAt: p => p.t,
 *     getGlideStart: p => p.glideStartSec,
 *     extensions: [new MotionExtension()],
 *   })
 * Times are epoch SECONDS (as on the wire). The map must repaint every frame
 * for the motion to animate (<Globe> does this).
 *
 * Precision: GLSL floats are 32-bit, and epoch seconds (~1.8e9) as float32
 * have a resolution of 128 s. So times never reach the GPU as epoch values.
 * Each layer keeps an integer epoch (`motionClock.epochSec`, set at init); the
 * time attributes are transformed on the CPU to `t - epochSec` (float64 math,
 * then stored as float32), and the `now` uniform is `Date.now()/1000 -
 * epochSec`, also computed in float64. The shader only subtracts two small
 * numbers. The epoch is rebased whenever it is more than REBASE_SEC old and
 * the layer updates, keeping values under ~1 h (float32 step < 0.5 ms).
 */
import { LayerExtension } from '@deck.gl/core'
import type { Accessor, DefaultProps, Layer, UpdateParameters } from '@deck.gl/core'
import { EARTH_RADIUS_M, GLIDE_MS, MIN_SPEED_MS, type LonLat } from './predict'

export type MotionExtensionProps<DataT = unknown> = {
  /** Where the plane was drawn when its last real position arrived. Default: no glide. */
  getGlideFrom?: Accessor<DataT, LonLat>
  /** Ground speed, m/s. null/NaN = stationary. */
  getSpeed?: Accessor<DataT, number | null>
  /** True track, degrees clockwise from north. null/NaN = stationary. */
  getHeading?: Accessor<DataT, number | null>
  /** Epoch seconds when the last real position was observed. */
  getObservedAt?: Accessor<DataT, number>
  /** Epoch seconds when the glide to the new position started. */
  getGlideStart?: Accessor<DataT, number>
  /** Freeze/override the clock (epoch ms). Default: Date.now() at draw time. */
  motionNowMs?: number | null
}

/** Rebase the float32 time origin when it gets older than this. */
export const REBASE_SEC = 3600

type MotionClock = { epochSec: number }

const defaultProps: DefaultProps<MotionExtensionProps> = {
  getGlideFrom: { type: 'accessor', value: [0, 0] },
  getSpeed: { type: 'accessor', value: 0 },
  getHeading: { type: 'accessor', value: null },
  getObservedAt: { type: 'accessor', value: 0 },
  // Epoch 0 => the glide ended decades ago => no glide.
  getGlideStart: { type: 'accessor', value: 0 },
  motionNowMs: null,
}

const glsl = String.raw
const glideSec = (GLIDE_MS / 1000).toFixed(4)

const uniformBlock = glsl`\
layout(std140) uniform motionUniforms {
  float now;
} motion;
`

const motionModule = {
  name: 'motion',
  vs: uniformBlock,
  uniformTypes: { now: 'f32' },
} as const

// Mirrors predict.ts line for line. Keep them in sync.
const vsDecl = glsl`\
in vec2 instanceMotionGlideFrom;
in float instanceMotionSpeed;
in float instanceMotionHeading;   // < 0 means unknown
in float instanceMotionObservedAt; // seconds since motionClock.epochSec
in float instanceMotionGlideStart; // seconds since motionClock.epochSec

const float MOTION_EARTH_RADIUS_M = ${EARTH_RADIUS_M.toFixed(1)};
const float MOTION_MIN_SPEED_MS = ${MIN_SPEED_MS.toFixed(1)};
const float MOTION_GLIDE_SEC = ${glideSec};
const float MOTION_DEG = 0.017453292519943295;

float motion_normalizeLon(float lon) {
  return mod(lon + 180.0, 360.0) - 180.0;
}

vec2 motion_predict(vec2 p, float speedMs, float headingDeg, float dtSec) {
  if (headingDeg < 0.0 || speedMs < MOTION_MIN_SPEED_MS) return p;
  float delta = speedMs * dtSec / MOTION_EARTH_RADIUS_M;
  if (!(delta > 0.0)) return p;
  float phi = p.y * MOTION_DEG;
  float theta = headingDeg * MOTION_DEG;
  float cosPhi = cos(phi);
  float sinPhi = sin(phi);
  float cosD = cos(delta);
  float sinD = sin(delta);
  float cosT = cos(theta);
  float sinT = sin(theta);
  float x = cosPhi * cosD - sinPhi * cosT * sinD;
  float y = sinT * sinD;
  float z = sinPhi * cosD + cosPhi * cosT * sinD;
  float lat2 = atan(z, length(vec2(x, y))) / MOTION_DEG;
  float lon2 = motion_normalizeLon(p.x + atan(y, x) / MOTION_DEG);
  return vec2(lon2, lat2);
}

vec2 motion_glide(vec2 from, vec2 to, float u) {
  float t = clamp(u, 0.0, 1.0);
  float dLon = to.x - from.x;
  if (dLon > 180.0) dLon -= 360.0;
  else if (dLon < -180.0) dLon += 360.0;
  return vec2(motion_normalizeLon(from.x + dLon * t), from.y + (to.y - from.y) * t);
}

vec2 motion_position(vec2 lastReal) {
  vec2 target = motion_predict(
    lastReal, instanceMotionSpeed, instanceMotionHeading,
    max(0.0, motion.now - instanceMotionObservedAt)
  );
  float u = (motion.now - instanceMotionGlideStart) / MOTION_GLIDE_SEC;
  if (u >= 1.0) return target;
  return motion_glide(instanceMotionGlideFrom, target, smoothstep(0.0, 1.0, u));
}
`

// Vertex attributes are read-only, so we shadow the layer's position
// attributes with locals of the same name at the top of main() (GLSL ES 3.00
// lets a local hide a global). motion_predicted is computed first, while
// instancePositions still names the real attribute. The fp64 low part
// belongs to the old position, so it is zeroed (float32 degrees are ~1 m
// accurate, plenty for a plane icon).
const vsMainStart = glsl`\
vec3 motion_predicted = vec3(motion_position(instancePositions.xy), instancePositions.z);
vec3 instancePositions = motion_predicted;
vec3 instancePositions64Low = vec3(0.0);
`

function normalizeHeading(h: number | null | undefined): number {
  if (h == null || !Number.isFinite(h)) return -1
  return ((h % 360) + 360) % 360
}

function normalizeSpeed(v: number | null | undefined): number {
  return v == null || !Number.isFinite(v) ? 0 : v
}

type MotionLayer = Layer<MotionExtensionProps & { data: unknown }>

export class MotionExtension extends LayerExtension {
  static defaultProps = defaultProps
  static extensionName = 'MotionExtension'

  getShaders(this: MotionLayer) {
    return {
      modules: [motionModule],
      inject: { 'vs:#decl': vsDecl, 'vs:#main-start': vsMainStart },
    }
  }

  initializeState(this: MotionLayer) {
    const attributeManager = this.getAttributeManager()
    if (!attributeManager) return
    const clock: MotionClock = { epochSec: Math.floor(Date.now() / 1000) }
    this.setState({ motionClock: clock })
    const relative = (t: number) => t - clock.epochSec
    // A missing glide start means "no glide": put it far in the past.
    const relativeGlide = (t: number) => (Number.isFinite(t) ? t - clock.epochSec : -1e9)
    attributeManager.addInstanced({
      instanceMotionGlideFrom: { size: 2, accessor: 'getGlideFrom' },
      instanceMotionSpeed: { size: 1, accessor: 'getSpeed', transform: normalizeSpeed },
      instanceMotionHeading: { size: 1, accessor: 'getHeading', transform: normalizeHeading },
      instanceMotionObservedAt: { size: 1, accessor: 'getObservedAt', transform: relative },
      instanceMotionGlideStart: { size: 1, accessor: 'getGlideStart', transform: relativeGlide },
    })
  }

  updateState(this: MotionLayer, _params: UpdateParameters<MotionLayer>) {
    const clock = this.state.motionClock as MotionClock | undefined
    const nowSec = Math.floor(Date.now() / 1000)
    if (!clock || nowSec - clock.epochSec < REBASE_SEC) return
    // Runs before this update's attribute pass, so the new epoch and the
    // recomputed time attributes reach the GPU together.
    clock.epochSec = nowSec
    const attributeManager = this.getAttributeManager()
    attributeManager?.invalidate('getObservedAt')
    attributeManager?.invalidate('getGlideStart')
  }

  draw(this: MotionLayer) {
    const clock = this.state.motionClock as MotionClock | undefined
    if (!clock) return
    const nowMs = this.props.motionNowMs ?? Date.now()
    this.setShaderModuleProps({ motion: { now: nowMs / 1000 - clock.epochSec } })
  }
}
