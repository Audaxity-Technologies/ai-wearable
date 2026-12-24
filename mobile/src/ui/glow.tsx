/**
 * Light for the AI screens: a soft radial glow behind them, and the voice orb.
 *
 * Both are drawn from the theme's own violet (`accent`) and pastels, so they
 * sit on cream by day and charcoal by night without a separate palette. The
 * glow is gentler on cream, where the same opacity would read as a stain.
 *
 * The orb listens. It is given loudness as shared values (0..1, updated on
 * the UI thread, see `useTalk`) and swells with the user's voice and with
 * Audaxity's, in two different colours, so you can see who is talking
 * without reading anything.
 */

import { useEffect, useId } from 'react';
import { StyleSheet, View, type ViewStyle } from 'react-native';
import Animated, {
  Easing,
  interpolate,
  ReduceMotion,
  useAnimatedStyle,
  useSharedValue,
  withRepeat,
  withTiming,
  type SharedValue,
} from 'react-native-reanimated';
import Svg, { Circle, Defs, Ellipse, LinearGradient, RadialGradient, Stop } from 'react-native-svg';

import { colors, currentScheme } from './theme';

/** A soft round light, absolutely placed. Put it first in a screen. */
export function Glow({
  size = 420,
  color = colors.accent,
  strength = 1,
  style,
}: {
  size?: number;
  color?: string;
  strength?: number;
  style?: ViewStyle;
}) {
  const id = useId();
  const peak = (currentScheme() === 'dark' ? 0.42 : 0.26) * strength;
  return (
    <View pointerEvents="none" style={[{ position: 'absolute', width: size, height: size }, style]}>
      <Svg width={size} height={size}>
        <Defs>
          <RadialGradient id={id} cx="50%" cy="50%" r="50%">
            <Stop offset="0" stopColor={color} stopOpacity={peak} />
            <Stop offset="0.45" stopColor={color} stopOpacity={peak * 0.45} />
            <Stop offset="1" stopColor={color} stopOpacity={0} />
          </RadialGradient>
        </Defs>
        <Circle cx={size / 2} cy={size / 2} r={size / 2} fill={`url(#${id})`} />
      </Svg>
    </View>
  );
}

function OrbBody({ size }: { size: number }) {
  const id = useId();
  return (
    <Svg width={size} height={size}>
      <Defs>
        <RadialGradient id={`${id}b`} cx="38%" cy="32%" r="72%">
          <Stop offset="0" stopColor="#FFFFFF" stopOpacity={0.95} />
          <Stop offset="0.28" stopColor={colors.pink} />
          <Stop offset="0.62" stopColor={colors.accent} />
          <Stop offset="1" stopColor={colors.accentDeep} />
        </RadialGradient>
      </Defs>
      <Circle cx={size / 2} cy={size / 2} r={size / 2} fill={`url(#${id}b)`} />
    </Svg>
  );
}

/** Two light streaks that turn slowly inside the orb. */
function Swirl({ size }: { size: number }) {
  const id = useId();
  return (
    <Svg width={size} height={size}>
      <Defs>
        <LinearGradient id={`${id}s`} x1="0" y1="0" x2="1" y2="1">
          <Stop offset="0" stopColor="#FFFFFF" stopOpacity={0.7} />
          <Stop offset="1" stopColor="#FFFFFF" stopOpacity={0} />
        </LinearGradient>
        <LinearGradient id={`${id}t`} x1="1" y1="0" x2="0" y2="1">
          <Stop offset="0" stopColor={colors.sky} stopOpacity={0.55} />
          <Stop offset="1" stopColor={colors.sky} stopOpacity={0} />
        </LinearGradient>
      </Defs>
      <Ellipse
        cx={size * 0.5}
        cy={size * 0.42}
        rx={size * 0.46}
        ry={size * 0.16}
        fill={`url(#${id}s)`}
        transform={`rotate(-28 ${size / 2} ${size / 2})`}
      />
      <Ellipse
        cx={size * 0.5}
        cy={size * 0.62}
        rx={size * 0.42}
        ry={size * 0.12}
        fill={`url(#${id}t)`}
        transform={`rotate(22 ${size / 2} ${size / 2})`}
      />
    </Svg>
  );
}

function useLoop(duration: number) {
  const t = useSharedValue(0);
  useEffect(() => {
    t.set(
      withRepeat(
        withTiming(1, { duration, easing: Easing.linear, reduceMotion: ReduceMotion.System }),
        -1,
        false,
      ),
    );
  }, [t, duration]);
  return t;
}

/**
 * The orb. `mic` and `voice` are loudness 0..1; without them it only breathes.
 * `active` makes it alive (turning, breathing); off, it rests and dims.
 */
export function VoiceOrb({
  size = 200,
  active,
  mic,
  voice,
}: {
  size?: number;
  active: boolean;
  mic?: SharedValue<number>;
  voice?: SharedValue<number>;
}) {
  const turn = useLoop(9000);
  const breath = useLoop(3200);
  const on = useSharedValue(active ? 1 : 0);
  useEffect(() => {
    on.set(withTiming(active ? 1 : 0, { duration: 400 }));
  }, [active, on]);

  const body = useAnimatedStyle(() => {
    const loud = Math.max(mic?.get() ?? 0, voice?.get() ?? 0);
    const rest = Math.sin(breath.get() * Math.PI * 2) * 0.02 * on.get();
    return {
      opacity: 0.55 + 0.45 * on.get(),
      transform: [{ scale: 0.92 + 0.08 * on.get() + rest + loud * 0.16 }],
    };
  });
  const swirl = useAnimatedStyle(() => ({
    transform: [{ rotate: `${turn.get() * 360}deg` }],
  }));
  // The user's voice lights a violet halo; Audaxity's, a pink one.
  const micHalo = useAnimatedStyle(() => {
    const v = mic?.get() ?? 0;
    return { opacity: on.get() * (0.15 + v * 0.7), transform: [{ scale: 1.05 + v * 0.45 }] };
  });
  const voiceHalo = useAnimatedStyle(() => {
    const v = voice?.get() ?? 0;
    return { opacity: on.get() * v * 0.8, transform: [{ scale: 1.05 + v * 0.5 }] };
  });

  const halo = size * 1.5;
  const centred = { position: 'absolute' as const, left: (halo - size) / 2, top: (halo - size) / 2 };
  return (
    <View pointerEvents="none" style={{ width: halo, height: halo }}>
      <Animated.View style={[StyleSheet.absoluteFill, micHalo]}>
        <Glow size={halo} color={colors.accent} strength={2} />
      </Animated.View>
      <Animated.View style={[StyleSheet.absoluteFill, voiceHalo]}>
        <Glow size={halo} color={colors.pink} strength={2.2} />
      </Animated.View>
      <Animated.View style={[centred, { width: size, height: size }, body]}>
        <OrbBody size={size} />
        <View
          style={[
            StyleSheet.absoluteFill,
            { borderRadius: size / 2, overflow: 'hidden' },
          ]}
        >
          <Animated.View style={[StyleSheet.absoluteFill, swirl]}>
            <Swirl size={size} />
          </Animated.View>
        </View>
      </Animated.View>
    </View>
  );
}

/** Loudness bars: driven by a level when given one, else gently by time. */
function LevelBar({
  index,
  level,
  color,
}: {
  index: number;
  level: SharedValue<number>;
  color: string;
}) {
  const t = useLoop(900 + (index % 4) * 170);
  const style = useAnimatedStyle(() => {
    const wobble = 0.55 + 0.45 * Math.sin((t.get() + index * 0.13) * Math.PI * 2);
    const v = level.get();
    return {
      transform: [{ scaleY: interpolate(v * wobble, [0, 1], [0.18, 1], 'clamp') }],
    };
  });
  return (
    <Animated.View style={[{ width: 4, height: 28, borderRadius: 2, backgroundColor: color }, style]} />
  );
}

/** A row of bars that follow `level` (0..1). Used while asking by voice. */
export function LevelBars({
  level,
  color = colors.accent,
  bars = 14,
}: {
  level: SharedValue<number>;
  color?: string;
  bars?: number;
}) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 3, height: 30 }}>
      {Array.from({ length: bars }, (_, i) => (
        <LevelBar key={i} index={i} level={level} color={color} />
      ))}
    </View>
  );
}

/**
 * The room's light: two soft glows that drift slowly behind a screen, and
 * brighten with `level` (0..1) when something is happening on it.
 */
export function Ambient({ width, level = 0 }: { width: number; level?: number }) {
  const a = useLoop(17000);
  const b = useLoop(23000);
  const lit = useSharedValue(level);
  useEffect(() => {
    lit.set(withTiming(level, { duration: 500 }));
  }, [level, lit]);
  const first = useAnimatedStyle(() => ({
    opacity: 0.75 + 0.25 * lit.get(),
    transform: [
      { translateX: Math.sin(a.get() * Math.PI * 2) * width * 0.08 },
      { translateY: Math.cos(a.get() * Math.PI * 2) * width * 0.05 },
      { scale: 1 + 0.12 * lit.get() },
    ],
  }));
  const second = useAnimatedStyle(() => ({
    opacity: 0.6 + 0.4 * lit.get(),
    transform: [
      { translateX: Math.cos(b.get() * Math.PI * 2) * width * 0.1 },
      { translateY: Math.sin(b.get() * Math.PI * 2) * width * 0.06 },
    ],
  }));
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <Animated.View style={[{ position: 'absolute', top: -width * 0.8, left: -width * 0.2 }, first]}>
        <Glow size={width * 1.4} />
      </Animated.View>
      <Animated.View style={[{ position: 'absolute', top: -width * 0.6, left: width * 0.3 }, second]}>
        <Glow size={width * 1.05} color={colors.pink} strength={0.55} />
      </Animated.View>
    </View>
  );
}
