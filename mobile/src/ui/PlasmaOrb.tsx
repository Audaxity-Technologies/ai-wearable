/**
 * The orb: a glass sphere of contained plasma, drawn by one fragment shader.
 *
 * Nothing here is a recorded animation. Every frame is computed from two
 * things: the conversation's state (`mode`) and what the voices actually
 * sound like (`levels`, measured from the real microphone and speaker audio).
 *
 *   low band   -> the sphere breathes and swells
 *   mid band   -> the plasma moves faster and the filaments light up
 *   high band  -> fine branches, sparks and surface ripples
 *   loudness   -> glow, core brightness, how far the membrane deforms
 *
 * The states differ in movement, not only colour: listening ripples in from
 * the membrane; speaking sends waves out from the core; thinking draws the
 * currents into a slow, tight swirl; muted and off settle and dim.
 *
 * All motion runs on accumulated phases (never `time * speed`), so changing
 * state or loudness bends the motion and never makes it jump. Inputs are
 * eased with a fast attack and a slow release.
 *
 * Quality adapts: if frames run slow the shader drops detail. If the shader
 * cannot be built at all, the SVG orb is shown instead.
 */

import { GLView, type ExpoWebGLRenderingContext } from 'expo-gl';
import { useEffect, useRef, useState, type RefObject } from 'react';
import { AccessibilityInfo, PixelRatio, Platform, View } from 'react-native';

import type { Levels } from '@/talk/levels';

import { VoiceOrb } from './glow';
import { colors, currentScheme } from './theme';

export type OrbMode =
  | 'idle'
  | 'connecting'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'muted'
  | 'off';

/** Where each state settles: energy, focus (swirl), speak, listen, dim. */
const TARGETS: Record<OrbMode, [number, number, number, number, number]> = {
  idle: [0.22, 0, 0, 0, 0],
  connecting: [0.5, 0.55, 0, 0, 0],
  listening: [0.55, 0, 0, 1, 0],
  thinking: [0.7, 1, 0, 0, 0],
  speaking: [0.7, 0, 1, 0, 0],
  muted: [0.1, 0, 0, 0, 0.8],
  off: [0.06, 0, 0, 0, 1],
};

const VERTEX = `
attribute vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }
`;

const FRAGMENT = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 uRes;
uniform float uT, uClock, uSwirl, uWave, uR;
uniform float uEnergy, uFocus, uSpeak, uListen, uDim, uDark, uStill;
uniform float uAmp, uLow, uMid, uHigh, uOct, uFine;
uniform vec3 uA, uB, uC;

float hash(vec3 p) {
  p = fract(p * 0.3183099 + vec3(0.1, 0.2, 0.3));
  p *= 17.0;
  return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
}
float noise(vec3 x) {
  vec3 i = floor(x);
  vec3 f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(mix(hash(i), hash(i + vec3(1, 0, 0)), f.x),
        mix(hash(i + vec3(0, 1, 0)), hash(i + vec3(1, 1, 0)), f.x), f.y),
    mix(mix(hash(i + vec3(0, 0, 1)), hash(i + vec3(1, 0, 1)), f.x),
        mix(hash(i + vec3(0, 1, 1)), hash(i + vec3(1, 1, 1)), f.x), f.y),
    f.z);
}
float fbm(vec3 p) {
  float a = 0.5, s = 0.0, tot = 0.0;
  for (int i = 0; i < 4; i++) {
    if (float(i) >= uOct) break;
    s += a * noise(p);
    tot += a;
    p = p * 2.03 + vec3(1.7, 9.2, 3.1);
    a *= 0.5;
  }
  return s / tot;
}
mat2 rot(float a) {
  float c = cos(a), s = sin(a);
  return mat2(c, -s, s, c);
}
// Thin bright veins where a warped field crosses its middle. The warp is
// what makes them branch, merge and drift instead of looping.
float veins(vec3 p, float sharp) {
  vec3 w = vec3(fbm(p + vec3(0.0, 0.0, uT * 0.30)),
                fbm(p + vec3(5.2, 1.3, -uT * 0.26)), 0.0);
  w.z = w.x * w.y * 2.0;
  float n = fbm(p * 1.25 + (w - 0.5) * 2.4 + vec3(0.0, 0.0, uT * 0.18));
  return pow(clamp(1.0 - abs(2.0 * n - 1.0), 0.0, 1.0), sharp);
}

void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * uRes) / min(uRes.x, uRes.y);
  float d = length(uv);
  float ang = atan(uv.y, uv.x);
  float move = 1.0 - uStill;

  float breath = sin(uClock * 1.0) * 0.02 * move;
  float R = uR * (1.0 + breath + (0.07 * uLow + 0.03 * uAmp) * move - 0.03 * uFocus);
  float wob = noise(vec3(cos(ang) * 1.4, sin(ang) * 1.4, uT * 0.7)) - 0.5;
  float rip = sin(ang * 7.0 + uWave * 0.8) * uHigh * uListen;
  float Rd = R * (1.0 + (wob * (0.03 + 0.16 * uAmp * (0.5 * uListen + uSpeak)) + rip * 0.012) * move);
  float r = d / Rd;

  vec3 white = vec3(1.0);
  vec3 glowCol = mix(uA, uB, 0.2 + 0.55 * uSpeak);

  // The air around the sphere.
  float halo = exp(-max(r - 1.0, 0.0) * 4.5);
  float hs = (0.2 + 0.5 * uAmp + 0.25 * uEnergy) * (1.0 - 0.75 * uDim);
  float ha = halo * hs * mix(0.5, 0.85, uDark);
  vec3 outCol = glowCol * ha;
  float outA = ha * mix(1.0, 0.5, uDark);
  // On a light page, a soft coloured shadow under it.
  vec2 sp = vec2(uv.x, uv.y + R * 1.2);
  float sh = exp(-(sp.x * sp.x) / (R * R * 0.45) - (sp.y * sp.y) / (R * R * 0.018));
  sh *= 0.2 * (1.0 - uDark) * (1.0 - 0.5 * uDim);
  outCol += uA * 0.55 * sh;
  outA += sh;

  vec3 col = outCol;
  float alpha = outA;

  if (r < 1.0) {
    float z = sqrt(1.0 - r * r);
    vec3 n = vec3(uv / Rd, z);

    vec3 p = n;
    p.xy = rot(uSwirl + uFocus * 2.0 * (1.0 - r)) * p.xy;
    p.xz = rot(uT * 0.12) * p.xz;
    p *= 1.0 + 0.5 * uFocus;

    float drive = clamp(uEnergy + 0.9 * uMid, 0.0, 1.4);
    float inner = smoothstep(1.02, 0.35, r);
    float v1 = veins(p * 2.1 + 3.0, mix(14.0, 8.0, min(drive, 1.0)));
    vec3 p2 = vec3(n.xy * 1.35, z * 0.6);
    p2.xy = rot(1.3 - uSwirl * 0.7) * p2.xy;
    p2.yz = rot(uT * 0.09 + 0.7) * p2.yz;
    float v2 = veins(p2 * 3.1 - 5.0, 12.0);
    float v3 = 0.0;
    if (uFine > 0.5) v3 = veins(p * 4.6 + 11.0, 18.0);
    float fil = (v1 * (0.35 + 0.9 * drive) + v2 * (0.2 + 0.5 * drive) + v3 * (0.12 + 1.4 * uHigh)) * inner;

    float c1 = fbm(p * 1.1 + vec3(uT * 0.1, 0.0, 4.0));
    float c2 = noise(p * 1.7 - uT * 0.15);
    vec3 field = mix(uA, uB, smoothstep(0.3, 0.7, c1));
    field = mix(field, uC, smoothstep(0.55, 0.9, c2));

    float core = exp(-r * r * (6.0 - 2.5 * uFocus)) * (0.28 + 0.6 * uAmp + 0.26 * uFocus + 0.18 * uEnergy);
    // Speaking: waves leave the core. Listening: ripples come in from the skin.
    float wave = pow(0.5 + 0.5 * sin(r * 13.0 - uWave), 6.0) * uSpeak * (0.15 + uAmp) * (1.0 - r * 0.6);
    float ripl = pow(0.5 + 0.5 * sin(r * 20.0 + uWave * 0.8 + wob * 6.0), 4.0) * uListen * uAmp * smoothstep(0.45, 1.0, r);

    vec3 pp = p * 6.5 + vec3(0.0, uT * 0.5, uT * 0.2);
    vec3 id = floor(pp);
    vec3 fr = fract(pp) - 0.5;
    float h = hash(id);
    float spark = smoothstep(0.16, 0.0, length(fr.xy + (vec2(h, fract(h * 7.3)) - 0.5) * 0.5));
    spark *= step(0.62, h) * (0.5 + 0.5 * sin(uClock * 3.0 + h * 40.0));
    spark *= inner * (0.25 + 1.6 * uHigh + 0.4 * uEnergy);

    float fres = pow(1.0 - z, 2.6);
    float spec = pow(max(dot(n, normalize(vec3(-0.45, 0.6, 0.66))), 0.0), 38.0);
    float spec2 = pow(max(dot(n, normalize(vec3(0.5, -0.6, 0.62))), 0.0), 14.0) * 0.25;

    // Night: dark glass, light from within.
    vec3 dk = mix(vec3(0.035, 0.025, 0.075), field * 0.22, 0.35 + 0.4 * z);
    dk += field * fil * 1.25 + white * pow(min(fil, 1.0), 3.0) * 0.45;
    dk += mix(field, white, 0.4) * core;
    dk += field * (wave * 0.9 + ripl * 0.7) + white * spark;
    dk += mix(uA, white, 0.35) * fres * (0.55 + 0.35 * uEnergy) + white * spec * 0.55 + field * spec2;

    // Day: a pearl, with the currents as pigment inside it.
    vec3 pearl = mix(vec3(1.0, 0.985, 0.995), mix(field, white, 0.72), 0.55);
    pearl = mix(pearl, mix(uA, white, 0.25), fres * 0.6);
    vec3 ink = mix(uA * 0.9, uB * 0.95, smoothstep(0.3, 0.7, c1));
    vec3 lt = mix(pearl, ink, clamp(fil * 0.95, 0.0, 0.88));
    lt = mix(lt, white, clamp(core * 0.9, 0.0, 1.0));
    lt = mix(lt, ink, clamp(wave * 0.7 + ripl * 0.5, 0.0, 0.6));
    lt += white * spark * 0.6;
    lt *= 1.0 - 0.16 * smoothstep(0.3, -1.0, n.y) * (1.0 - z * 0.5);
    lt += white * spec * 0.8;

    vec3 body = mix(lt, dk, uDark);
    float grey = dot(body, vec3(0.3, 0.59, 0.11));
    body = mix(body, vec3(grey), uDim * 0.6) * (1.0 - 0.3 * uDim * uDark);

    float aa = smoothstep(1.0, 1.0 - 2.5 / (Rd * min(uRes.x, uRes.y)), r);
    col = mix(outCol, body, aa);
    alpha = mix(outA, 1.0, aa);
  }

  float fade = smoothstep(0.5, mix(uR, 0.5, 0.35), d);
  gl_FragColor = vec4(col * fade, clamp(alpha, 0.0, 1.0) * fade);
}
`;

const UNIFORMS = [
  'uRes', 'uT', 'uClock', 'uSwirl', 'uWave', 'uR', 'uEnergy', 'uFocus', 'uSpeak',
  'uListen', 'uDim', 'uDark', 'uStill', 'uAmp', 'uLow', 'uMid', 'uHigh', 'uOct',
  'uFine', 'uA', 'uB', 'uC',
] as const;

function rgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1, 7), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}
function mixRgb(a: number[], b: number[], t: number): [number, number, number] {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
}

/** Detail steps, best first: [octaves, fine branches]. */
const QUALITY: [number, number][] = [[4, 1], [3, 1], [3, 0], [2, 0]];

export function PlasmaOrb({
  size,
  mode,
  levels,
  compact = false,
  paused = false,
}: {
  /** The square it is drawn in. The sphere takes ~60% of it (76% compact). */
  size: number;
  mode: OrbMode;
  levels?: RefObject<Levels>;
  /** A small orb: bigger in its square, cheaper to draw. */
  compact?: boolean;
  /** Stop drawing (the screen is not in front). */
  paused?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  const [still, setStill] = useState(false);
  const live = useRef({ mode, paused, still, compact });
  const stop = useRef<(() => void) | null>(null);
  const wake = useRef<(() => void) | null>(null);

  useEffect(() => {
    live.current = { mode, paused, still, compact };
    if (!paused) wake.current?.();
  }, [mode, paused, still, compact]);

  useEffect(() => {
    let on = true;
    void AccessibilityInfo.isReduceMotionEnabled().then((v) => on && setStill(v));
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', setStill);
    return () => {
      on = false;
      sub.remove();
    };
  }, []);

  useEffect(() => () => stop.current?.(), []);

  function onContextCreate(gl: ExpoWebGLRenderingContext) {
    const compile = (kind: number, source: string) => {
      const shader = gl.createShader(kind);
      if (!shader) return null;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      return gl.getShaderParameter(shader, gl.COMPILE_STATUS) ? shader : null;
    };
    const vs = compile(gl.VERTEX_SHADER, VERTEX);
    const fs = compile(gl.FRAGMENT_SHADER, FRAGMENT);
    const program = gl.createProgram();
    if (!vs || !fs || !program) return setFailed(true);
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return setFailed(true);
    gl.useProgram(program);

    const quad = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(program, 'aPos');
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);
    gl.disable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);

    const u = {} as Record<(typeof UNIFORMS)[number], WebGLUniformLocation | null>;
    for (const name of UNIFORMS) u[name] = gl.getUniformLocation(program, name);

    const dark = currentScheme() === 'dark';
    const accent = rgb(colors.accent);
    // By day the pastels are too pale to read as pigment, so they lean
    // toward the theme's own deeper tones.
    const second = dark ? rgb(colors.pink) : mixRgb(rgb(colors.pink), rgb(colors.coral), 0.45);
    const third = dark ? rgb(colors.sky) : mixRgb(rgb(colors.sky), rgb(colors.accentDeep), 0.45);
    gl.uniform3f(u.uA, ...accent);
    gl.uniform3f(u.uB, ...second);
    gl.uniform3f(u.uC, ...third);
    gl.uniform1f(u.uDark, dark ? 1 : 0);

    // Eased state, and phases that only ever move forward.
    const s = { energy: 0, focus: 0, speak: 0, listen: 0, dim: 1, amp: 0, low: 0, mid: 0, high: 0 };
    const phase = { t: Math.random() * 40, clock: 0, swirl: 0, wave: 0 };
    let quality = live.current.compact ? 1 : 0;
    let slow = 0;
    let frames = 0;
    let last = 0;
    let frame = 0;
    let running = false;
    let dead = false;

    const ease = (from: number, to: number, dt: number, up: number, down: number) =>
      from + (to - from) * (1 - Math.exp(-dt * (to > from ? up : down)));

    const draw = (now: number) => {
      if (dead) return;
      if (live.current.paused) {
        running = false;
        return;
      }
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
      last = now;

      const [energy, focus, speak, listen, dim] = TARGETS[live.current.mode];
      s.energy = ease(s.energy, energy, dt, 3, 2);
      s.focus = ease(s.focus, focus, dt, 2.2, 2.2);
      s.speak = ease(s.speak, speak, dt, 5, 4);
      s.listen = ease(s.listen, listen, dt, 5, 4);
      s.dim = ease(s.dim, dim, dt, 2, 2.5);

      // Whoever is making sound drives the orb; cutting in hands it over.
      const lv = levels?.current;
      const mic = lv?.mic ?? [0, 0, 0, 0];
      const voice = lv?.voice ?? [0, 0, 0, 0];
      const src = voice[0] > mic[0] ? voice : mic;
      const hear = live.current.mode === 'off' || live.current.mode === 'idle' ? 0 : 1;
      s.amp = ease(s.amp, src[0] * hear, dt, 22, 5);
      s.low = ease(s.low, src[1] * hear, dt, 16, 4);
      s.mid = ease(s.mid, src[2] * hear, dt, 18, 5);
      s.high = ease(s.high, src[3] * hear, dt, 26, 8);

      const calm = live.current.still ? 0.15 : 1;
      phase.clock += dt * calm;
      phase.t += dt * calm * (0.35 + s.energy * 0.7 + s.mid * 1.1);
      phase.swirl += dt * calm * s.focus * 0.9;
      phase.wave += dt * calm * (4 + s.amp * 5);

      const w = gl.drawingBufferWidth;
      const h = gl.drawingBufferHeight;
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(u.uRes, w, h);
      gl.uniform1f(u.uT, phase.t);
      gl.uniform1f(u.uClock, phase.clock);
      gl.uniform1f(u.uSwirl, phase.swirl);
      gl.uniform1f(u.uWave, phase.wave);
      gl.uniform1f(u.uR, live.current.compact ? 0.38 : 0.3);
      gl.uniform1f(u.uEnergy, s.energy);
      gl.uniform1f(u.uFocus, s.focus);
      gl.uniform1f(u.uSpeak, s.speak);
      gl.uniform1f(u.uListen, s.listen);
      gl.uniform1f(u.uDim, s.dim);
      gl.uniform1f(u.uStill, live.current.still ? 1 : 0);
      gl.uniform1f(u.uAmp, s.amp);
      gl.uniform1f(u.uLow, s.low);
      gl.uniform1f(u.uMid, s.mid);
      gl.uniform1f(u.uHigh, s.high);
      gl.uniform1f(u.uOct, QUALITY[quality][0]);
      gl.uniform1f(u.uFine, QUALITY[quality][1]);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.endFrameEXP();

      // Slow frames for a second: draw less detail from now on.
      frames += 1;
      if (frames > 30) {
        slow = dt > 0.026 ? slow + 1 : Math.max(0, slow - 1);
        if (slow > 45 && quality < QUALITY.length - 1) {
          quality += 1;
          slow = 0;
        }
      }
      frame = requestAnimationFrame(draw);
    };

    const start = () => {
      if (running || dead) return;
      running = true;
      last = 0;
      frame = requestAnimationFrame(draw);
    };
    wake.current = start;
    stop.current = () => {
      dead = true;
      cancelAnimationFrame(frame);
      wake.current = null;
      gl.deleteBuffer(quad);
      gl.deleteProgram(program);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
    };
    start();
  }

  if (failed) {
    const ball = size * (compact ? 0.5 : 0.4);
    return (
      <View style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}>
        <VoiceOrb size={ball} active={mode !== 'off' && mode !== 'muted'} />
      </View>
    );
  }

  // Phones have far more pixels than this needs: draw fewer, then scale up.
  const scale = Platform.OS === 'web' || compact ? 1 : PixelRatio.get() > 2.5 ? 0.6 : 0.75;
  const drawn = Math.round(size * scale);
  return (
    <View pointerEvents="none" style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}>
      <GLView
        key={currentScheme()}
        msaaSamples={0}
        style={{ width: drawn, height: drawn, transform: [{ scale: size / drawn }] }}
        onContextCreate={onContextCreate}
      />
    </View>
  );
}
