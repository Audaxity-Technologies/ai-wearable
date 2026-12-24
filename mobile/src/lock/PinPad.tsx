/**
 * Six dots and ten keys. Used to open the lock and to choose a PIN.
 *
 * Its own keys rather than the phone's keyboard: the same on every phone,
 * reachable with one thumb, and nothing typed goes through a third-party
 * keyboard app.
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Platform, StyleSheet, View } from 'react-native';
import Animated, {
  ReduceMotion,
  useAnimatedStyle,
  useSharedValue,
  withSequence,
  withTiming,
} from 'react-native-reanimated';

import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, font, space, themed } from '@/ui/theme';

export const PIN_LENGTH = 6;
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];

export function PinPad({
  onPin,
  disabled,
  wrong,
  corner,
}: {
  /** Called with all six. The dots clear when it settles. */
  onPin: (pin: string) => Promise<void> | void;
  disabled?: boolean;
  /** Raise it to shake the dots. */
  wrong: number;
  /** Beside the zero: the fingerprint, where there is one. */
  corner?: ReactNode;
}) {
  const [pin, setPin] = useState('');
  // Two quick taps can both land before the first is drawn.
  const typed = useRef('');
  const [busy, setBusy] = useState(false);
  const off = !!disabled || busy;

  const shift = useSharedValue(0);
  useEffect(() => {
    if (!wrong) return;
    const to = (x: number) => withTiming(x, { duration: 55, reduceMotion: ReduceMotion.System });
    shift.set(withSequence(to(-9), to(9), to(-6), to(6), to(0)));
  }, [wrong, shift]);
  const shake = useAnimatedStyle(() => ({ transform: [{ translateX: shift.get() }] }));

  const press = useCallback(
    (key: string) => {
      if (off) return;
      const before = typed.current;
      if (key !== 'back' && before.length === PIN_LENGTH) return;
      const next = key === 'back' ? before.slice(0, -1) : before + key;
      typed.current = next;
      setPin(next);
      if (next.length < PIN_LENGTH || key === 'back') return;
      setBusy(true);
      void Promise.resolve(onPin(next)).finally(() => {
        typed.current = '';
        setPin('');
        setBusy(false);
      });
    },
    [off, onPin],
  );

  // In a browser people type.
  useEffect(() => {
    if (Platform.OS !== 'web') return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.target as HTMLElement | null)?.tagName === 'INPUT') return;
      if (/^\d$/.test(event.key)) press(event.key);
      else if (event.key === 'Backspace') press('back');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [press]);

  const key = (label: string, spoken: string, child: ReactNode, value: string) => (
    <Tap
      key={value}
      accessibilityRole="button"
      accessibilityLabel={spoken}
      disabled={off}
      onPress={() => press(value)}
      style={[styles.key, label ? styles.keyFilled : null]}
    >
      {child}
    </Tap>
  );

  return (
    <View style={styles.wrap}>
      <Animated.View
        style={[styles.dots, shake]}
        accessible
        accessibilityLabel={`${pin.length} of ${PIN_LENGTH} numbers entered`}
        accessibilityLiveRegion="polite"
      >
        {Array.from({ length: PIN_LENGTH }, (_, i) => (
          <View key={i} style={[styles.dot, i < pin.length && styles.dotOn]} />
        ))}
      </Animated.View>
      <View style={[styles.keys, { opacity: off ? 0.4 : 1 }]}>
        {KEYS.map((n) => key(n, n, <Text style={styles.number}>{n}</Text>, n))}
        <View style={styles.key}>{corner}</View>
        {key('0', '0', <Text style={styles.number}>0</Text>, '0')}
        {key('', 'Delete the last number', <Icon name="backspace" size={24} color={colors.textDim} />, 'back')}
      </View>
    </View>
  );
}

const KEY = 72;
const styles = themed(() =>
  StyleSheet.create({
    wrap: { alignItems: 'center', gap: space.xl },
    dots: { flexDirection: 'row', gap: 16, height: 20, alignItems: 'center' },
    dot: { width: 14, height: 14, borderRadius: 7, borderWidth: 2, borderColor: colors.textDim },
    dotOn: { backgroundColor: colors.accent, borderColor: colors.accent },
    keys: {
      flexDirection: 'row',
      flexWrap: 'wrap',
      width: KEY * 3 + space.lg * 2,
      columnGap: space.lg,
      rowGap: space.md,
    },
    key: { width: KEY, height: KEY, borderRadius: KEY / 2, alignItems: 'center', justifyContent: 'center' },
    keyFilled: { backgroundColor: colors.surface },
    number: { fontFamily: font.displayMedium, fontSize: 28, lineHeight: 34, color: colors.text },
  }),
);
