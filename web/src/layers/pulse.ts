/** Expanding, fading rings animated in the shader (one uniform per frame, no CPU work). */
import { LayerExtension, type Layer } from '@deck.gl/core'

export const PULSE_PERIOD_MS = 2400

const glsl = String.raw

/** Expands rings and fades them over one period, all in sync. */
export class PulseExtension extends LayerExtension {
  static extensionName = 'PulseExtension'

  getShaders() {
    return {
      modules: [
        {
          name: 'pulse',
          vs: 'layout(std140) uniform pulseUniforms { float phase; } pulse;\n',
          uniformTypes: { phase: 'f32' },
        },
      ],
      inject: {
        'vs:DECKGL_FILTER_SIZE': glsl`size *= 1.0 + 1.8 * pulse.phase;`,
        'vs:DECKGL_FILTER_COLOR': glsl`color.a *= (1.0 - pulse.phase) * (1.0 - pulse.phase);`,
      },
    }
  }

  draw(this: Layer) {
    const phase = (Date.now() % PULSE_PERIOD_MS) / PULSE_PERIOD_MS
    this.setShaderModuleProps({ pulse: { phase } })
  }
}
