/**
 * Motion, in three pieces and no more.
 *
 * - `Appear`: content rises in once when a screen opens, staggered by
 *   `index`, so the eye is led down the page in reading order.
 * - `Tap`: anything pressable sinks slightly under the finger, so a
 *   tap is felt before the next screen arrives.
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
  FadeInDown,
  ReduceMotion,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withRepeat,
  withSpring,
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
      entering={FadeInDown.duration(380)
        .delay(Math.min(index, 8) * 55)
        .springify()
        .damping(18)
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
  scaleTo = 0.97,
  ...props
}: Omit<PressableProps, 'style'> & {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  scaleTo?: number;
}) {
  const scale = useSharedValue(1);
  const animated = useAnimatedStyle(() => ({ transform: [{ scale: scale.get() }] }));
  const spring = { damping: 15, stiffness: 320, reduceMotion: ReduceMotion.System };
  return (
    <AnimatedPressable
      accessibilityRole="button"
      {...props}
      onPressIn={(e) => {
        scale.set(withSpring(scaleTo, spring));
        props.onPressIn?.(e);
      }}
      onPressOut={(e) => {
        scale.set(withSpring(1, spring));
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
