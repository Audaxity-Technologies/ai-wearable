/**
 * What anyone holding the phone sees while Audaxity is locked.
 *
 * Recording still works from here. It is one-way (nothing said can be read
 * back without opening the lock), and having to unlock first would lose the
 * moment. Nothing on this screen says whose app it is or what is in it.
 */

import { useCallback } from 'react';
import { Alert, Platform, ScrollView, StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useApi } from '@/api/hooks';
import { useRecorder } from '@/recording/useRecorder';
import { useLock } from '@/store/lock';
import { useSession } from '@/store/session';
import { LinkButton, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Logo } from '@/ui/Logo';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, formatDuration, radius, space, themed, type } from '@/ui/theme';

import { UnlockPanel } from './UnlockPanel';

export function LockScreen() {
  const insets = useSafeAreaInsets();
  const api = useApi();
  const signOut = useSession((s) => s.signOut);
  // Mounted here as well as on Home, so what is recorded keeps uploading.
  const { status, start, stop } = useRecorder(api);
  const recording = status.state === 'recording';
  const busy = status.state === 'starting' || status.state === 'stopping';

  // They needed the password, so the PIN is gone: straight to a new one.
  const opened = useCallback(({ forgotPin }: { forgotPin: boolean }) => {
    if (forgotPin) useLock.setState({ next: '/privacy' });
  }, []);

  const leave = () => {
    if (Platform.OS === 'web') return void signOut();
    Alert.alert('Sign out of Audaxity?', 'You will need your email and password to sign in again.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: () => void signOut() },
    ]);
  };

  return (
    <Screen>
      <ScrollView
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={[
          styles.page,
          { paddingTop: insets.top + space.xl, paddingBottom: insets.bottom + space.lg },
        ]}
      >
        <View style={styles.head}>
          <Logo size={56} />
          <Text style={type.title} accessibilityRole="header">
            Audaxity is locked
          </Text>
        </View>

        <UnlockPanel title="Open Audaxity" onOpened={opened} />

        <View style={styles.foot}>
          <Tap
            accessibilityRole="button"
            accessibilityLabel={recording ? 'Stop recording' : 'Start recording'}
            disabled={busy}
            onPress={() => void (recording ? stop() : start())}
            style={[styles.record, recording && { backgroundColor: colors.coral }, busy && { opacity: 0.5 }]}
          >
            <Icon
              name={recording ? 'stop' : 'mic'}
              size={20}
              color={recording ? colors.onPastel : colors.text}
            />
            <Text style={[styles.recordText, recording && { color: colors.onPastel }]}>
              {recording ? `Recording ${formatDuration(status.elapsedSeconds)}. Stop` : 'Record without opening'}
            </Text>
          </Tap>
          {status.error ? <Text style={[type.dim, { color: colors.danger }]}>{status.error}</Text> : null}
          <LinkButton title="Sign out" tone="dim" onPress={leave} />
        </View>
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    page: { flexGrow: 1, alignItems: 'center', justifyContent: 'space-between', gap: space.xl, paddingHorizontal: space.xl },
    head: { alignItems: 'center', gap: space.md },
    foot: { alignItems: 'center', gap: space.md },
    record: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      minHeight: 48,
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    recordText: { fontSize: 14.5, fontWeight: '600', color: colors.text },
  }),
);
