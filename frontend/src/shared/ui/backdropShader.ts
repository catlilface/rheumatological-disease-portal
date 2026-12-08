/** Colours of the backdrop for one theme, as linear 0–1 RGB triples. */
export type BackdropPalette = {
  base: readonly [number, number, number]
  deep: readonly [number, number, number]
  mint: readonly [number, number, number]
  light: readonly [number, number, number]
  /** How strongly the moving light folds show, 0–1. */
  sheen: number
}

const rgb = (r: number, g: number, b: number) =>
  [r / 255, g / 255, b / 255] as const

export const backdropPalettes: Record<'light' | 'dark', BackdropPalette> = {
  light: {
    base: rgb(234, 244, 249),
    deep: rgb(128, 184, 210),
    mint: rgb(150, 212, 190),
    light: rgb(255, 255, 255),
    sheen: 0.85,
  },
  dark: {
    base: rgb(12, 27, 38),
    deep: rgb(30, 98, 130),
    mint: rgb(26, 106, 90),
    light: rgb(136, 204, 230),
    sheen: 0.42,
  },
}

const vertexSource = `
attribute vec2 aPosition;
varying vec2 vUv;
void main() {
  vUv = aPosition * 0.5 + 0.5;
  gl_Position = vec4(aPosition, 0.0, 1.0);
}
`

/* Slow domain-warped noise. The field folds like silk: broad light and dark
   areas drift apart and together, and soft highlights run along the folds.
   The motion reads through lightness and shape, not only through hue. */
export const backdropFragmentSource = `
precision mediump float;
varying vec2 vUv;
uniform vec2 uAspect;
uniform float uTime;
uniform vec3 uBase;
uniform vec3 uDeep;
uniform vec3 uMint;
uniform vec3 uLight;
uniform float uSheen;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  mat2 turn = mat2(0.8, 0.6, -0.6, 0.8);
  for (int i = 0; i < 3; i++) {
    v += a * noise(p);
    p = turn * p * 2.02;
    a *= 0.5;
  }
  return v;
}

void main() {
  vec2 p = vUv * uAspect * 1.35;
  float t = uTime * 0.03;

  vec2 q = vec2(fbm(p + vec2(0.0, t)), fbm(p + vec2(5.2, 1.3) - t));
  vec2 r = vec2(
    fbm(p + 2.6 * q + vec2(1.7, 9.2) + 0.7 * t),
    fbm(p + 2.6 * q + vec2(8.3, 2.8) - 0.6 * t)
  );
  float f = fbm(p + 2.2 * r);

  vec3 color = mix(uBase, uDeep, smoothstep(0.28, 0.72, f));
  color = mix(color, uMint, smoothstep(0.4, 0.85, r.x) * 0.6);

  // Highlights along the folds of the warped field.
  float fold = 1.0 - abs(sin(f * 7.0 + r.y * 2.0 - t * 2.0));
  float sheen = pow(fold, 5.0) * smoothstep(0.35, 0.75, f);
  color = mix(color, uLight, sheen * uSheen);

  // A soft vignette keeps the edges calm and the middle readable.
  vec2 c = vUv - 0.5;
  color = mix(color, uBase, smoothstep(0.25, 0.75, dot(c, c) * 2.2) * 0.35);

  gl_FragColor = vec4(color, 1.0);
}
`

export type BackdropRenderer = {
  resize(width: number, height: number): void
  setPalette(palette: BackdropPalette): void
  draw(seconds: number): void
  destroy(): void
}

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    gl.deleteShader(shader)
    return null
  }
  return shader
}

function openContext(canvas: HTMLCanvasElement) {
  try {
    return canvas.getContext('webgl', {
      alpha: false,
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: 'low-power',
      preserveDrawingBuffer: false,
    })
  } catch {
    return null
  }
}

/** Sets up the backdrop shader on a canvas, or returns null without WebGL. */
export function createBackdropRenderer(
  canvas: HTMLCanvasElement,
): BackdropRenderer | null {
  const gl = openContext(canvas)
  if (!gl) return null

  const vertex = compile(gl, gl.VERTEX_SHADER, vertexSource)
  const fragment = compile(gl, gl.FRAGMENT_SHADER, backdropFragmentSource)
  const program = gl.createProgram()
  if (!vertex || !fragment || !program) return null
  gl.attachShader(program, vertex)
  gl.attachShader(program, fragment)
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
  gl.useProgram(program)

  const buffer = gl.createBuffer()
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 3, -1, -1, 3]),
    gl.STATIC_DRAW,
  )
  const position = gl.getAttribLocation(program, 'aPosition')
  gl.enableVertexAttribArray(position)
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0)

  const at = (name: string) => gl.getUniformLocation(program, name)
  const uniforms = {
    aspect: at('uAspect'),
    time: at('uTime'),
    base: at('uBase'),
    deep: at('uDeep'),
    mint: at('uMint'),
    light: at('uLight'),
    sheen: at('uSheen'),
  }

  return {
    resize(width, height) {
      canvas.width = width
      canvas.height = height
      gl.viewport(0, 0, width, height)
      const long = Math.max(width, height, 1)
      gl.uniform2f(uniforms.aspect, width / long, height / long)
    },
    setPalette(palette) {
      gl.uniform3fv(uniforms.base, palette.base)
      gl.uniform3fv(uniforms.deep, palette.deep)
      gl.uniform3fv(uniforms.mint, palette.mint)
      gl.uniform3fv(uniforms.light, palette.light)
      gl.uniform1f(uniforms.sheen, palette.sheen)
    },
    draw(seconds) {
      gl.uniform1f(uniforms.time, seconds)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    },
    destroy() {
      gl.deleteBuffer(buffer)
      gl.deleteProgram(program)
      gl.deleteShader(vertex)
      gl.deleteShader(fragment)
    },
  }
}
