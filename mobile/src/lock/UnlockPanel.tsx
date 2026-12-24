/**
 * PIN, fingerprint or password, and what to say when it does not work. The
 * lock screen and "is it you?" are both this, with something around it.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AppState, Platform, StyleSheet, TextInput, View } from 'react-native';

import { Button, LinkButton } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, radius, space, themed, type } from '@/ui/theme';

import { PinPad } from './PinPad';
import { useUnlock, whyNot } from './unlock';

function clock(seconds: number): string {
  return seconds < 60
    ? `${seconds} seconds`
    : `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} minutes`;
}

export function UnlockPanel({
  title,
  onOpened,
}: {
  /** On the phone's own fingerprint box. */
  title: string;
  onOpened?: (opened: { forgotPin: boolean }) => void;
}) {
  const { api, deviceId, withSecret, withFinger, fingerprint } = useUnlock();
  const [password, setPassword] = useState('');
  const [byPassword, setByPassword] = useState(false);
  const [pinOff, setPinOff] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [wrong, setWrong] = useState(0);
  const [wait, setWait] = useState(0);
  const [busy, setBusy] = useState(false);

  /** How long to wait, and whether the PIN still works: the server knows. */
  const ask = useCallback(async () => {
    try {
      const status = await api!.lockStatus(deviceId);
      setWait(status.wait_seconds);
      setPinOff(status.pin_off);
      if (status.pin_off) setByPassword(true);
    } catch {
      // Offline. Trying will say so.
    }
  }, [api, deviceId]);
  useEffect(() => {
    const soon = setTimeout(() => void ask(), 0);
    return () => clearTimeout(soon);
  }, [ask]);

  const waiting = wait > 0;
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => setWait((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(timer);
  }, [waiting]);

  const attempt = useCallback(
    async (open: () => Promise<{ failed_since: number; pin_off: boolean }>) => {
      setProblem(null);
      setBusy(true);
      try {
        const opened = await open();
        if (opened.failed_since > 0 && Platform.OS !== 'web') {
          Alert.alert(
            opened.failed_since === 1 ? 'One wrong try' : `${opened.failed_since} wrong tries`,
            'Since Audaxity was last opened. If that was not you, change your PIN in Settings, Privacy lock.',
          );
        }
        onOpened?.({ forgotPin: opened.pin_off || byPassword });
      } catch (error) {
        const why = whyNot(error);
        setProblem(why);
        if (why) setWrong((n) => n + 1);
        void ask();
      } finally {
        setBusy(false);
      }
    },
    [ask, onOpened, byPassword],
  );

  const finger = useCallback(() => void attempt(() => withFinger(title)), [attempt, withFinger, title]);

  // Offered at once, and again on coming back to the app.
  const offered = useRef(false);
  useEffect(() => {
    if (!fingerprint) return;
    if (!offered.current && AppState.currentState === 'active') {
      offered.current = true;
      finger();
    }
    const change = AppState.addEventListener('change', (state) => {
      if (state === 'background') offered.current = false;
      else if (state === 'active' && !offered.current) {
        offered.current = true;
        finger();
      }
    });
    return () => change.remove();
  }, [fingerprint, finger]);

  const say = waiting ? `Too many tries. Wait ${clock(wait)}.` : problem;

  return (
    <View style={styles.wrap}>
      <Text
        accessibilityLiveRegion="assertive"
        style={[type.dim, styles.say, say ? { color: colors.danger } : null]}
      >
        {say ??
          (byPassword
            ? pinOff
              ? 'The PIN is off after ten wrong tries. Enter your account password.'
              : 'Enter your account password.'
            : 'Enter your PIN')}
      </Text>

      {byPassword ? (
        <View style={styles.password}>
          <TextInput
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            autoCapitalize="none"
            autoComplete="current-password"
            autoFocus
            placeholder="Password"
            placeholderTextColor={colors.textFaint}
            accessibilityLabel="Account password"
            onSubmitEditing={() => password && void attempt(() => withSecret({ password }))}
            style={styles.input}
          />
          <Button
            title="Open"
            loading={busy}
            disabled={!password || waiting}
            onPress={() => void attempt(() => withSecret({ password }))}
          />
        </View>
      ) : (
        <PinPad
          wrong={wrong}
          disabled={waiting}
          onPin={(pin) => attempt(() => withSecret({ pin }))}
          corner={
            fingerprint ? (
              <Tap accessibilityRole="button" accessibilityLabel="Use your fingerprint" onPress={finger} style={styles.finger}>
                <Icon name="fingerprint" size={34} color={colors.accent} />
              </Tap>
            ) : null
          }
        />
      )}

      {pinOff && byPassword ? null : (
        <LinkButton
          tone="dim"
          title={byPassword ? 'Use the PIN' : 'Forgot the PIN?'}
          onPress={() => {
            setProblem(null);
            setByPassword(!byPassword);
          }}
        />
      )}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    wrap: { alignItems: 'center', gap: space.lg, alignSelf: 'stretch' },
    say: { textAlign: 'center', minHeight: 38, maxWidth: 320 },
    password: { alignSelf: 'stretch', maxWidth: 360, width: '100%', gap: space.md, marginHorizontal: 'auto' },
    input: {
      color: colors.text,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
      borderRadius: radius.md,
      paddingHorizontal: space.lg,
      minHeight: 52,
      fontSize: 16,
    },
    finger: { width: 72, height: 72, alignItems: 'center', justifyContent: 'center' },
  }),
);
