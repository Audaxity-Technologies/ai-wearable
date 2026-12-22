/**
 * Motion, in three pieces and no more.
 *
 * - `Appear`: content fades in once when a screen opens. No movement:
 *   cards that slid or bounced into place every time a screen opened
 *   made the whole app feel restless.
 * - `Tap`: anything pressable dims a little under the finger. No spring,
 *   no hover lift: buttons stay where they are.
 * - `Pulse`: the one looping animation, kept for the record button
 *   while recording. If several things pulsed, none of them would
 *   catch the eye.
 *
 * All three respect the phone's "remove animations" setting, through
 * Reanimated's `ReduceMotion.System`.
 */

import { type ReactNode, useEffect } from 'react';
import { Pressable, type PressableProps, type StyleProp, type ViewStyle } from 'react-native';
import Animated, {
  Easing,
  FadeIn,
  ReduceMotion,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withRepeat,
  withTiming,
} from 'react-native-reanimated';

export function Appear({
  children,
  index = 0,
  style,
}: {
  children: ReactNode;
  index?: number;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <Animated.View
      entering={FadeIn.duration(160)
        .delay(Math.min(index, 4) * 25)
        .reduceMotion(ReduceMotion.System)}
      style={style}
    >
      {children}
    </Animated.View>
  );
}

const AnimatedPressable = Animated.createAnimatedComponent(Pressable);

export function Tap({
  children,
  style,
  scaleTo = 0.985,
  ...props
}: Omit<PressableProps, 'style'> & {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  scaleTo?: number;
}) {
  const press = useSharedValue(0);
  const animated = useAnimatedStyle(() => ({
    opacity: 1 - press.get() * 0.15,
    transform: [{ scale: 1 - press.get() * (1 - scaleTo) }],
  }));
  const timing = { duration: 90, reduceMotion: ReduceMotion.System };
  return (
    <AnimatedPressable
      accessibilityRole="button"
      {...props}
      onPressIn={(e) => {
        press.set(withTiming(1, timing));
        props.onPressIn?.(e);
      }}
      onPressOut={(e) => {
        press.set(withTiming(0, { ...timing, duration: 140 }));
        props.onPressOut?.(e);
      }}
      style={[style, animated]}
    >
      {children}
    </AnimatedPressable>
  );
}

/** A ring that breathes outwards while `active`. */
export function Pulse({
  active,
  color,
  size,
}: {
  active: boolean;
  color: string;
  size: number;
}) {
  const t = useSharedValue(0);
  useEffect(() => {
    t.set(active
      ? withRepeat(
          withTiming(1, {
            duration: 1600,
            easing: Easing.out(Easing.quad),
            reduceMotion: ReduceMotion.System,
          }),
          -1,
          false,
        )
      : withTiming(0, { duration: 200 }));
  }, [active, t]);
  const ring = useAnimatedStyle(() => ({
    opacity: active ? 0.55 * (1 - t.get()) : 0,
    transform: [{ scale: 1 + t.get() * 0.45 }],
  }));
  return (
    <Animated.View
      pointerEvents="none"
      style={[
        {
          position: 'absolute',
          width: size,
          height: size,
          borderRadius: size / 2,
          borderWidth: 3,
          borderColor: color,
        },
        ring,
      ]}
    />
  );
}

/**
 * A live marker: a solid dot with a soft halo that keeps breathing out.
 * Used for "recording now" and the tip of today's Lifeline.
 */
export function Beacon({ color, size }: { color: string; size: number }) {
  const t = useSharedValue(0);
  useEffect(() => {
    t.set(
      withRepeat(
        withTiming(1, {
          duration: 1800,
          easing: Easing.out(Easing.quad),
          reduceMotion: ReduceMotion.System,
        }),
        -1,
        false,
      ),
    );
  }, [t]);
  const halo = useAnimatedStyle(() => ({
    opacity: 0.5 * (1 - t.get()),
    transform: [{ scale: 1 + t.get() * 1.6 }],
  }));
  return (
    <Animated.View
      pointerEvents="none"
      style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}
    >
      <Animated.View
        style={[
          { position: 'absolute', width: size, height: size, borderRadius: size / 2, backgroundColor: color },
          halo,
        ]}
      />
      <Animated.View
        style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color }}
      />
    </Animated.View>
  );
}

function WaveBar({ index, active, color }: { index: number; active: boolean; color: string }) {
  const h = useSharedValue(0.3);
  useEffect(() => {
    h.set(
      active
        ? withDelay(
            index * 110,
            withRepeat(
              withTiming(1, {
                duration: 420 + (index % 3) * 140,
                easing: Easing.inOut(Easing.quad),
                reduceMotion: ReduceMotion.System,
              }),
              -1,
              true,
            ),
          )
        : withTiming(0.3, { duration: 250 }),
    );
  }, [active, index, h]);
  const style = useAnimatedStyle(() => ({ transform: [{ scaleY: 0.25 + h.get() * 0.75 }] }));
  return (
    <Animated.View
      style={[{ width: 5, height: 34, borderRadius: 3, backgroundColor: color }, style]}
    />
  );
}

/** A small live waveform: moving while `active`, resting otherwise. */
export function Waveform({ active, color, bars = 9 }: { active: boolean; color: string; bars?: number }) {
  return (
    <Animated.View style={{ flexDirection: 'row', alignItems: 'center', gap: 4, height: 36 }}>
      {Array.from({ length: bars }, (_, i) => (
        <WaveBar key={i} index={i} active={active} color={color} />
      ))}
    </Animated.View>
  );
}
