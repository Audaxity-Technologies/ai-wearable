/**
 * The privacy lock: turning it on, how it opens, and what is kept private.
 *
 * Off until somebody wants it. A lock nobody asked for is a lock they turn
 * off, or forget the PIN to.
 */

import { useRouter } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Switch, View } from 'react-native';

import { useApi } from '@/api/hooks';
import type { SessionSummary } from '@/api/types';
import { PinPad } from '@/lock/PinPad';
import { fingerprintState, useUnlock, whyNot } from '@/lock/unlock';
import { useLock } from '@/store/lock';
import { Button, Card, ErrorBanner, FilterChips, NavRow, Row, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Text } from '@/ui/Text';
import { colors, formatWhen, space, themed, type } from '@/ui/theme';

const AFTER = [
  { seconds: 0, label: 'At once' },
  { seconds: 60, label: '1 minute' },
  { seconds: 300, label: '5 minutes' },
  { seconds: 900, label: '15 minutes' },
];

/** Chosen twice, so a slip is caught before it becomes the PIN. */
function ChoosePin({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const api = useApi();
  const [first, setFirst] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [wrong, setWrong] = useState(0);

  const entered = async (pin: string) => {
    setProblem(null);
    if (first === null) return setFirst(pin);
    if (pin !== first) {
      setFirst(null);
      setWrong((n) => n + 1);
      return setProblem('Those two were different. Start again.');
    }
    try {
      useLock.getState().open(await api!.setLockPin(pin));
      useLock.getState().remember({ on: true, offered: true });
      onDone();
    } catch (error) {
      setFirst(null);
      setWrong((n) => n + 1);
      setProblem(whyNot(error) ?? 'That did not work. Try again.');
    }
  };

  return (
    <View style={styles.choose}>
      <Text style={type.heading}>{first === null ? 'Choose a PIN' : 'Enter it once more'}</Text>
      <Text
        accessibilityLiveRegion="polite"
        style={[type.dim, { textAlign: 'center', minHeight: 38 }, problem ? { color: colors.danger } : null]}
      >
        {problem ??
          (first === null
            ? 'Six numbers. Not your birthday or the PIN of your phone.'
            : 'So that a slip does not become your PIN.')}
      </Text>
      <PinPad onPin={entered} wrong={wrong} />
      <Button title="Cancel" variant="ghost" onPress={onCancel} />
    </View>
  );
}

function PrivateList() {
  const api = useApi();
  const router = useRouter();
  const [rows, setRows] = useState<SessionSummary[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  // Leaving this screen puts them away again.
  useEffect(() => () => useLock.setState({ reading: null }), []);

  const show = async () => {
    setProblem(null);
    try {
      setRows(await api!.privateConversations());
    } catch (error) {
      setProblem(whyNot(error));
    }
  };

  return (
    <Card>
      <Text style={type.heading}>Private conversations</Text>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        Left out of search, answers, tasks, summaries and Live, even while
        Audaxity is open. To add one, open it and choose Make private.
      </Text>
      {problem ? <ErrorBanner message={problem} /> : null}
      {rows === null ? (
        <Button title="Show them" variant="secondary" onPress={() => void show()} style={{ marginTop: space.md }} />
      ) : rows.length === 0 ? (
        <Text style={[type.body, { marginTop: space.md }]}>None yet.</Text>
      ) : (
        rows.map((row) => (
          <NavRow
            key={row.id}
            icon="lock"
            title={row.title ?? 'Untitled conversation'}
            detail={formatWhen(row.started_at)}
            onPress={() => {
              useLock.setState({ reading: row.id });
              router.push(`/conversation/${row.id}`);
            }}
          />
        ))
      )}
    </Card>
  );
}

export default function PrivacyScreen() {
  const { api, setFingerprint } = useUnlock();
  const on = useLock((s) => s.on);
  const after = useLock((s) => s.afterSeconds);
  const fingerprint = useLock((s) => s.fingerprint);
  const remember = useLock((s) => s.remember);
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const finger = fingerprintState();

  const run = useCallback(async (work: () => Promise<void>) => {
    setProblem(null);
    setBusy(true);
    try {
      await work();
    } catch (error) {
      setProblem(whyNot(error));
    } finally {
      setBusy(false);
    }
  }, []);

  if (choosing) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={styles.container}>
          <ChoosePin onDone={() => setChoosing(false)} onCancel={() => setChoosing(false)} />
        </ScrollView>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        {problem ? <ErrorBanner message={problem} /> : null}
        <Card>
          <Row style={{ gap: space.md }}>
            <View style={[styles.mark, on && { backgroundColor: colors.mint }]}>
              <Icon name={on ? 'lock' : 'lock_open'} size={24} color={on ? colors.onPastel : colors.textDim} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={type.heading}>{on ? 'Privacy lock is on' : 'Privacy lock is off'}</Text>
              <Text style={[type.dim, { marginTop: 2 }]}>
                {on
                  ? fingerprint ? 'Your fingerprint or PIN opens it.' : 'Your PIN opens it.'
                  : 'Anyone holding this phone unlocked can read and ask about everything in Audaxity.'}
              </Text>
            </View>
          </Row>
          {on ? null : (
            <>
              <Text style={[type.dim, { marginTop: space.md }]}>
                With it on, everything here needs your PIN or fingerprint, and
                notifications stop showing what they are about. Recording
                still starts without it.
              </Text>
              <Button title="Set a PIN" onPress={() => setChoosing(true)} style={{ marginTop: space.md }} />
            </>
          )}
        </Card>

        {on ? (
          <>
            <Card>
              {finger !== 'unavailable' ? (
                <Row style={{ justifyContent: 'space-between', marginBottom: space.lg }}>
                  <View style={{ flex: 1 }}>
                    <Text style={type.heading}>Fingerprint</Text>
                    <Text style={[type.dim, { marginTop: 2 }]}>
                      {finger === 'none'
                        ? 'Add a fingerprint in your phone’s settings first.'
                        : 'Checked by the phone. Audaxity never sees it. The PIN still works.'}
                    </Text>
                  </View>
                  <Switch
                    accessibilityLabel="Open with fingerprint"
                    value={fingerprint}
                    disabled={busy || finger !== 'ready'}
                    onValueChange={(next) => void run(() => setFingerprint(next))}
                    trackColor={{ false: colors.line, true: colors.mint }}
                    thumbColor={fingerprint ? colors.ink : colors.surface}
                  />
                </Row>
              ) : null}
              <Text style={type.heading}>Lock after leaving the app</Text>
              <View style={{ marginHorizontal: -space.lg, marginTop: space.sm }}>
                <FilterChips
                  options={AFTER.map((a) => a.label)}
                  index={AFTER.findIndex((a) => a.seconds === after)}
                  onChange={(i) =>
                    void run(async () => {
                      await api!.setLockAfter(AFTER[i].seconds);
                      remember({ afterSeconds: AFTER[i].seconds });
                    })
                  }
                />
              </View>
              <Text style={[type.tiny, { marginTop: space.sm }]}>Closing the app always locks it.</Text>
            </Card>

            <PrivateList />

            <Card>
              <NavRow icon="pin" title="Change the PIN" onPress={() => setChoosing(true)} />
              <NavRow
                icon="phonelink_lock"
                title="Lock everywhere now"
                detail="This phone and any other signed in to your account"
                onPress={() =>
                  void run(async () => {
                    await api!.lockEverywhere();
                    useLock.getState().close();
                  })
                }
              />
              <NavRow
                icon="lock_open"
                title="Turn the lock off"
                detail="Private conversations come back into search and answers"
                onPress={() =>
                  void run(async () => {
                    await api!.turnLockOff();
                    useLock.getState().forget();
                  })
                }
              />
            </Card>
          </>
        ) : null}

        <Card>
          <Text style={type.heading}>What this does and does not do</Text>
          <Text style={[type.dim, { marginTop: space.sm }]}>
            The server refuses to show anything until you have proved it is
            you, so getting past this app’s screens shows nothing. Your voice
            is never enough on its own: voices can be recorded and copied.
          </Text>
          <Text style={[type.dim, { marginTop: space.sm }]}>
            It cannot help with someone who knows your PIN, or with what you
            read out loud. If you forget the PIN, your account password opens
            it.
          </Text>
        </Card>
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    container: { padding: space.lg, paddingBottom: space.xxl, width: '100%', maxWidth: 720, alignSelf: 'center' },
    choose: { alignItems: 'center', gap: space.sm, paddingTop: space.lg },
    mark: {
      width: 48,
      height: 48,
      borderRadius: 24,
      alignItems: 'center',
      justifyContent: 'center',
      backgroundColor: colors.surfaceAlt,
    },
  }),
);
